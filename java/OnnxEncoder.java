package com.musicomr.app;

import java.nio.FloatBuffer;
import java.util.Collections;
import ai.onnxruntime.OnnxTensor;
import ai.onnxruntime.OrtEnvironment;
import ai.onnxruntime.OrtSession;
import ai.onnxruntime.OrtSession.SessionOptions;

/**
 * Encoder del transformer corriendo con onnxruntime.
 *
 * Mismo contrato que LiteRTModel (load / runFloat / close) para que
 * Staff2Score use uno u otro segun la extension del archivo: el modelo 617 se
 * distribuye como ONNX cuantizado a int8 (convertirlo a TFLite requiere
 * ai_edge_torch, que solo corre en Linux), y el 414 era .tflite.
 *
 * Entrada: imagen normalizada [1, 1, 256, 1280]. Salida: contexto
 * [1, 1280, 512] aplanado, que es lo que espera el decoder.
 */
public class OnnxEncoder {
    private static final long[] INPUT_SHAPE = new long[]{1, 1, 256, 1280};

    private OrtEnvironment env;
    private OrtSession session;
    private String inputName;

    public void load(String path, int threads) throws Exception {
        this.env = OrtEnvironment.getEnvironment();
        SessionOptions options = new SessionOptions();
        options.setIntraOpNumThreads(threads);
        this.session = env.createSession(path, options);
        options.close();
        this.inputName = this.session.getInputNames().iterator().next();
    }

    public float[] runFloat(FloatBuffer image) throws Exception {
        OnnxTensor input = OnnxTensor.createTensor(this.env, image, INPUT_SHAPE);
        OrtSession.Result result = null;
        try {
            result = this.session.run(Collections.singletonMap(this.inputName, input));
            OnnxTensor output = (OnnxTensor) result.get(0);
            FloatBuffer fb = output.getFloatBuffer();
            float[] context = new float[fb.remaining()];
            fb.get(context);
            return context;
        } finally {
            input.close();
            if (result != null) {
                result.close();
            }
        }
    }

    public void close() throws Exception {
        if (this.session != null) {
            this.session.close();
            this.session = null;
        }
    }
}
