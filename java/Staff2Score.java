package com.musicomr.app;

import java.nio.FloatBuffer;
import java.util.HashMap;
import ai.onnxruntime.OnnxTensor;
import ai.onnxruntime.OrtEnvironment;
import ai.onnxruntime.OrtException;
import ai.onnxruntime.OrtSession;
import ai.onnxruntime.OrtSession.SessionOptions;
import com.musicomr.app.LiteRTModel;
import com.musicomr.app.OnnxEncoder;

public class Staff2Score {
    private OrtEnvironment env;
    // Encoder: uno de los dos, segun la extension del archivo (ver load()).
    private LiteRTModel encoder;
    private OnnxEncoder onnxEncoder;
    private OrtSession decoder;
    private static final int NUM_CACHE_LAYERS = 32;
    private static final int CACHE_HEADS = 8;
    private static final int CACHE_DIM = 64;
    private static final int MAX_SEQ_LEN = 608;

    // Margen de confianza del token de ritmo en cada paso de la ultima
    // decodificacion (ver marginOf). Lo lee Python para saber DONDE conviene
    // reintentar cuando sospecha que la decodificacion se desvio.
    private float[] rhythm_margins = new float[MAX_SEQ_LEN];

    // Paso en el que hay que forzar el SEGUNDO token de ritmo mas probable en
    // vez del primero, o -1 para decodificar normal. Es la unica forma de
    // explorar otra rama: el decoder es greedy y determinista, asi que
    // reintentar tal cual devuelve exactamente el mismo resultado.
    private int second_best_at = -1;

    public float[] getRhythmMargins() {
        return this.rhythm_margins;
    }

    public void setSecondBestAt(int step) {
        this.second_best_at = step;
    }

    /**
     * Indice del valor mas alto del tensor de salida.
     *
     * Acepta las dos formas posibles: logits float (modelo actual, que expone
     * la distribucion completa) o el token ya elegido como long (modelo viejo,
     * que traia el argmax horneado en el grafo).
     */
    private static long argmaxOf(OnnxTensor tensor) throws OrtException {
        Object valor = tensor.getValue();
        float[] logits = flattenLogits(valor);
        if (logits == null) {
            return ((long[]) valor)[0];
        }
        int mejor = 0;
        for (int i = 1; i < logits.length; i++) {
            if (logits[i] > logits[mejor]) {
                mejor = i;
            }
        }
        return (long) mejor;
    }

    /**
     * Indice del SEGUNDO valor mas alto. Si el modelo no expone logits no hay
     * segunda opcion posible y se devuelve la primera (equivale a no reintentar).
     */
    private static long secondBestOf(OnnxTensor tensor) throws OrtException {
        float[] logits = flattenLogits(tensor.getValue());
        if (logits == null || logits.length < 2) {
            return argmaxOf(tensor);
        }
        int mejor = 0;
        int segundo = -1;
        for (int i = 1; i < logits.length; i++) {
            if (logits[i] > logits[mejor]) {
                segundo = mejor;
                mejor = i;
            } else if (segundo < 0 || logits[i] > logits[segundo]) {
                segundo = i;
            }
        }
        return (long) (segundo < 0 ? mejor : segundo);
    }

    /**
     * Diferencia entre el logit elegido y el del segundo candidato. Cuanto mas
     * chica, menos seguro estuvo el modelo en ese paso. Devuelve
     * Float.POSITIVE_INFINITY si el modelo no expone logits (no se puede saber).
     */
    private static float marginOf(OnnxTensor tensor) throws OrtException {
        float[] logits = flattenLogits(tensor.getValue());
        if (logits == null || logits.length < 2) {
            return Float.POSITIVE_INFINITY;
        }
        float mejor = Float.NEGATIVE_INFINITY;
        float segundo = Float.NEGATIVE_INFINITY;
        for (float v : logits) {
            if (v > mejor) {
                segundo = mejor;
                mejor = v;
            } else if (v > segundo) {
                segundo = v;
            }
        }
        return mejor - segundo;
    }

    /**
     * Aplana la salida del grafo a un float[] de logits, o null si el tensor
     * no trae logits (formato viejo con el argmax adentro).
     * La forma esperada es [1, 1, vocab].
     */
    private static float[] flattenLogits(Object valor) {
        if (valor instanceof float[][][]) {
            return ((float[][][]) valor)[0][0];
        }
        if (valor instanceof float[][]) {
            return ((float[][]) valor)[0];
        }
        if (valor instanceof float[]) {
            return (float[]) valor;
        }
        return null;
    }

    public void load(String path_encoder, String path_decoder, String threads) throws Exception{
        // Load Encoder. El modelo 617 viene en ONNX (int8); el 414 era .tflite.
        // Se decide por la extension para poder volver a un modelo viejo sin
        // tocar codigo.
        if (path_encoder.endsWith(".onnx")) {
            this.onnxEncoder = new OnnxEncoder();
            this.onnxEncoder.load(path_encoder, Integer.parseInt(threads));
        } else {
            this.encoder = new LiteRTModel();
            this.encoder.load(path_encoder, Integer.parseInt(threads));
        }

        // Load Decoder
        this.env = OrtEnvironment.getEnvironment();

        SessionOptions options = new SessionOptions();

        HashMap<String, String> xnnpack = new HashMap<String, String>();
        xnnpack.put("intra_op_num_threads", threads);
        // XNNPACK solo existe en el build de onnxruntime para Android. Si no
        // esta disponible (otro build, o un dispositivo donde falla), se sigue
        // en CPU comun en vez de no poder cargar el modelo.
        try {
            options.addXnnpack(xnnpack);
        } catch (OrtException e) {
            options.setIntraOpNumThreads(Integer.parseInt(threads));
        }

        this.decoder = env.createSession(path_decoder, options); 
        options.close();
    }

    public long[][] run(FloatBuffer image) throws Exception{
        float[] context = (this.onnxEncoder != null)
                ? this.onnxEncoder.runFloat(image)
                : this.encoder.runFloat(image);
        return decode(context);
    }

    public long[][] decode(float[] context_fb) throws OrtException{
        long out_rhythm = 1;
        long out_pitch = 0;
        long out_lift = 0;
        long out_articulations = 0;
        long out_pos = 0;
        long out_slur = 0;

        OnnxTensor context = OnnxTensor.createTensor(env, FloatBuffer.wrap(context_fb), new long[]{1, 1280, 512});
        OnnxTensor empty_context = OnnxTensor.createTensor(
                    env, 
                    FloatBuffer.wrap(new float[0]), 
                    new long[]{1, 0, 512}
                );

        String[] kvInputNames = new String[NUM_CACHE_LAYERS];
        String[] kvOutputNames = new String[NUM_CACHE_LAYERS];
        for (int i = 0; i < NUM_CACHE_LAYERS; i++) {
            kvInputNames[i]  = "cache_in"  + i;
            kvOutputNames[i] = "cache_out" + i;
        }
        
        // Create empty KV cache tensors
        OnnxTensor[] cache = new OnnxTensor[NUM_CACHE_LAYERS];
        for (int i = 0; i < NUM_CACHE_LAYERS; i++) {
            cache[i] = OnnxTensor.createTensor(
                env,
                FloatBuffer.wrap(new float[0]),
                new long[]{1, CACHE_HEADS, 0, CACHE_DIM}
            ); 
        }
        
        // Create array to save symbol results
        long[][] token_output = new long[6][MAX_SEQ_LEN];
        // Confianza del token de ritmo en cada paso (ver marginOf).
        this.rhythm_margins = new float[MAX_SEQ_LEN];
        OrtSession.Result previousResult = null;

        // Inference Loop
        for (int step = 0; step < MAX_SEQ_LEN; step++) {
            OnnxTensor x_rhythm = OnnxTensor.createTensor(this.env, new long[][] {{out_rhythm}});
            OnnxTensor x_lift = OnnxTensor.createTensor(this.env, new long[][] {{out_lift}});
            OnnxTensor x_pitch = OnnxTensor.createTensor(this.env, new long[][] {{out_pitch}});
            OnnxTensor x_articulations =OnnxTensor.createTensor(this.env, new long[][] {{out_articulations}});
            OnnxTensor x_slur = OnnxTensor.createTensor(this.env, new long[][] {{out_slur}});
            OnnxTensor x_step = OnnxTensor.createTensor(env, new long[]{step});
            HashMap<String, OnnxTensor> inputs = new HashMap<String, OnnxTensor>();

            if (step == 0){
                inputs.put("context", context);
            }
            else {
                inputs.put("context", empty_context);
            }
            inputs.put("lifts", x_lift);
            inputs.put("pitchs", x_pitch);
            inputs.put("rhythms", x_rhythm);
            inputs.put("articulations", x_articulations);
            inputs.put("slurs", x_slur);
            inputs.put("cache_len", x_step);

            for (int i = 0; i < NUM_CACHE_LAYERS; i++) {
                    inputs.put(kvInputNames[i], cache[i]);
                }
            OrtSession.Result result = decoder.run(inputs);

            // Free the memory of the previous result
            // This is done now because the kv cache input
            // uses the tensors within the result

            if (previousResult != null) {
                previousResult.close();
                previousResult = null;
                for (int i = 0; i < NUM_CACHE_LAYERS; i++) {
                    cache[i] = null;
                }
            }

            // Convert Results to individual OnnxTensors
            OnnxTensor rhythmsp = (OnnxTensor) result.get("out_rhythms").get();
            OnnxTensor liftsp = (OnnxTensor) result.get("out_lifts").get();
            OnnxTensor pitchsp = (OnnxTensor) result.get("out_pitchs").get();
            OnnxTensor articulationsp = (OnnxTensor) result.get("out_articulations").get();
            OnnxTensor positionsp = (OnnxTensor) result.get("out_positions").get();
            OnnxTensor slursp = (OnnxTensor) result.get("out_slurs").get();

            // El decoder devuelve los LOGITS crudos (float, [1, 1, vocab]) y el
            // argmax se hace aca. Antes el grafo traia el argmax adentro y
            // devolvia directamente el token (long[]), pero asi se perdia el
            // resto de la distribucion: sin ella no se puede saber que otras
            // opciones barajo el modelo, y por lo tanto no hay forma de
            // reintentar por la segunda mejor opcion cuando la decodificacion
            // se desvia (el decoder es greedy y realimenta cada token, asi que
            // un solo paso en falso arruina todo lo que sigue).
            //
            // Se sigue soportando el formato viejo (long[]) para no romper si
            // quedo un modelo anterior en el dispositivo.
            out_rhythm = (step == this.second_best_at)
                    ? secondBestOf(rhythmsp)
                    : argmaxOf(rhythmsp);
            out_lift = argmaxOf(liftsp);
            out_pitch = argmaxOf(pitchsp);
            out_articulations = argmaxOf(articulationsp);
            out_pos = argmaxOf(positionsp);
            out_slur = argmaxOf(slursp);

            // Margen de confianza de ESTE paso: cuanto le saco el token elegido
            // al segundo. Sirve para ubicar donde dudo mas el modelo.
            rhythm_margins[step] = marginOf(rhythmsp);

            // Add result to result arrays
            // We use +1 because of the model outputs 0, it would not be possible to find 
            // the end of the sequence (array is filled with 0)
            token_output[0][step] = out_rhythm + 1;
            token_output[1][step] = out_lift + 1;
            token_output[2][step] = out_pitch + 1;
            token_output[3][step] = out_articulations + 1;
            token_output[4][step] = out_pos + 1;
            token_output[5][step] = out_slur + 1;

            // Close tensors
            x_lift.close();
            x_rhythm.close();
            x_articulations.close();
            x_pitch.close();
            x_slur.close();
            x_step.close();

            // EOS Token
            if (out_rhythm == 2) {
                result.close();
                break;
            }

            // Update KV Cache
            for (int i = 0; i < NUM_CACHE_LAYERS; i++) {
                // Close the previous step's tensor memory allocation
                if (cache[i] != null) {
                    cache[i].close(); 
                }
                // Grab the newly accumulated cache from this step's output
                OnnxTensor newCacheLayer = (OnnxTensor) result.get(kvOutputNames[i]).get();
                cache[i] = newCacheLayer; 
            }
            previousResult = result;
        }

        // After finishing we can close all tensors
        context.close();
        empty_context.close();

        if (previousResult != null) {
            previousResult.close();
        }
        else {
            for (OnnxTensor c : cache) {
                if (c != null) c.close();
            }
        }
        return token_output;
    }

    public void unload_model() throws Exception {
        if (this.encoder != null) {
            this.encoder.close();
            this.encoder = null;
        }
        if (this.onnxEncoder != null) {
            this.onnxEncoder.close();
            this.onnxEncoder = null;
        }
        this.decoder.close();
    }
}
