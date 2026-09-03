package com.musicomr.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;

/**
 * Servicio en primer plano que mantiene vivo el proceso mientras se transcribe
 * una partitura.
 *
 * Por que hace falta: el OMR corre en un hilo comun dentro del proceso de la
 * app (ver MUSICOmr.start_inference). Si el usuario se va a otra aplicacion,
 * Android considera ese proceso "en cache" y lo congela o lo mata, asi que la
 * transcripcion queda a medias; con PDFs largos eso obligaba a quedarse mirando
 * la pantalla sin poder hacer otra cosa. Un servicio en primer plano (con su
 * notificacion visible, que Android exige) sube la prioridad del proceso y el
 * trabajo sigue en segundo plano.
 *
 * IMPORTANTE: este servicio se declara SIN android:process en el manifiesto, de
 * modo que vive en el MISMO proceso que la actividad. Esa es justamente la
 * intencion: asi alcanza con encenderlo y apagarlo alrededor del trabajo que ya
 * existe, sin mover el pipeline de OMR a otro proceso ni inventar un canal de
 * comunicacion para el progreso.
 */
public class OmrForegroundService extends Service {

    private static final String CHANNEL_ID = "musicomr_procesando";
    private static final int NOTIFICATION_ID = 4321;

    @Override
    public IBinder onBind(Intent intent) {
        // No es un bound service: solo se arranca y se detiene.
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String texto = "Transcribiendo partitura...";
        if (intent != null && intent.getStringExtra("text") != null) {
            texto = intent.getStringExtra("text");
        }

        crearCanal();
        Notification notificacion = construirNotificacion(texto);

        // Desde Android 10 (API 29) hay que declarar el tipo de servicio, y
        // desde Android 14 es obligatorio que coincida con el del manifiesto.
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, notificacion,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(NOTIFICATION_ID, notificacion);
        }

        // START_NOT_STICKY: si el sistema igual lo mata, no tiene sentido que lo
        // reviva solo, porque el trabajo de Python que acompanaba ya no esta.
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        try {
            if (Build.VERSION.SDK_INT >= 24) {
                stopForeground(Service.STOP_FOREGROUND_REMOVE);
            } else {
                stopForeground(true);
            }
        } catch (Exception e) {
            // Nunca debe impedir que el servicio termine.
        }
        super.onDestroy();
    }

    /** Desde Android 8 toda notificacion necesita un canal o no se muestra. */
    private void crearCanal() {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager manager =
                (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null || manager.getNotificationChannel(CHANNEL_ID) != null) {
            return;
        }
        NotificationChannel canal = new NotificationChannel(
                CHANNEL_ID, "Procesamiento de partituras", NotificationManager.IMPORTANCE_LOW);
        canal.setDescription("Aviso mientras se transcribe una partitura en segundo plano");
        canal.setShowBadge(false);
        manager.createNotificationChannel(canal);
    }

    private Notification construirNotificacion(String texto) {
        // Al tocar la notificacion se vuelve a la app en vez de abrir otra copia.
        PendingIntent alTocar = null;
        try {
            Intent abrir = getPackageManager().getLaunchIntentForPackage(getPackageName());
            if (abrir != null) {
                abrir.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
                // Desde Android 12 hay que declarar si el PendingIntent es mutable.
                int flags = PendingIntent.FLAG_UPDATE_CURRENT;
                if (Build.VERSION.SDK_INT >= 23) {
                    flags |= PendingIntent.FLAG_IMMUTABLE;
                }
                alTocar = PendingIntent.getActivity(this, 0, abrir, flags);
            }
        } catch (Exception e) {
            alTocar = null;
        }

        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= 26) {
            builder = new Notification.Builder(this, CHANNEL_ID);
        } else {
            builder = new Notification.Builder(this);
        }

        builder.setContentTitle("MUSICOmr")
                .setContentText(texto)
                .setSmallIcon(getApplicationInfo().icon)
                .setOngoing(true);

        if (alTocar != null) {
            builder.setContentIntent(alTocar);
        }
        return builder.build();
    }
}
