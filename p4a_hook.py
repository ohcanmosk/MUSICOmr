"""
Hook de python-for-android (se engancha desde buildozer.spec: p4a.hook).

Existe por una sola razon: declarar OmrForegroundService en el AndroidManifest.

Por que hace falta un hook y no alcanza con buildozer.spec:

  - `android.extra_manifest_application_arguments` NO sirve: su contenido se
    inyecta ENTRE LOS ATRIBUTOS de la etiqueta <application ...> (ver la
    plantilla AndroidManifest.tmpl.xml de p4a), asi que un <service> ahi genera
    XML invalido y el build muere en gradle.
  - `android.extra_manifest_xml` inyecta dentro de <manifest>, fuera de
    <application>, y un <service> no es valido ahi.
  - El mecanismo `native_services` de p4a pone el <service> en el lugar correcto
    pero NO emite android:foregroundServiceType, y buildozer ni siquiera lo
    expone. Con targetSdk 34+ un servicio en primer plano sin tipo declarado
    hace que startForeground() lance MissingForegroundServiceTypeException.
  - `services =` de buildozer si soporta el tipo, pero fuerza
    android:process=":service_<nombre>": un proceso aparte, que no sirve para
    mantener vivo el proceso donde realmente corre el OMR.

p4a llama a after_apk_build() despues de que build.py genero el manifiesto y
antes de que corra gradle, que es exactamente la ventana que necesitamos.
"""

import os

# El <service> que hay que agregar. Sin android:process a proposito: asi corre
# en el MISMO proceso que la actividad, que es lo que eleva la prioridad del
# proceso donde vive el hilo de OMR.
SERVICIO = """
        <service
            android:name="com.musicomr.app.OmrForegroundService"
            android:exported="false"
            android:foregroundServiceType="dataSync" />
"""

# Gradle usa el sourceSet por defecto, o sea src/main/AndroidManifest.xml. Se
# prueban tambien otras ubicaciones por si cambia el bootstrap.
CANDIDATOS = (
    os.path.join("src", "main", "AndroidManifest.xml"),
    "AndroidManifest.xml",
)


def _buscar_manifiesto(toolchain):
    """Devuelve la ruta del manifiesto que va a consumir gradle."""
    bases = [os.getcwd()]
    # p4a corre el hook con cwd = dist_dir, pero no cuesta nada no depender de eso.
    dist = getattr(toolchain, "_dist", None)
    dist_dir = getattr(dist, "dist_dir", None)
    if dist_dir:
        bases.insert(0, dist_dir)

    for base in bases:
        for candidato in CANDIDATOS:
            ruta = os.path.join(base, candidato)
            if os.path.isfile(ruta):
                return ruta
    return None


def after_apk_build(toolchain):
    ruta = _buscar_manifiesto(toolchain)
    if ruta is None:
        raise RuntimeError(
            "p4a_hook: no se encontro AndroidManifest.xml para declarar "
            "OmrForegroundService. Sin esa declaracion el servicio en primer "
            "plano no existe y la transcripcion se corta al pasar a segundo "
            "plano."
        )

    with open(ruta, encoding="utf-8") as f:
        manifiesto = f.read()

    # Idempotente: un build incremental puede reusar un manifiesto ya parcheado.
    if "OmrForegroundService" in manifiesto:
        # print y no eprint: esto es un script de build, y su salida tiene que
        # quedar en el log de buildozer.
        print(f"p4a_hook: el servicio ya estaba declarado en {ruta}")  # noqa: T201
        return

    if "</application>" not in manifiesto:
        # Se falla a proposito en vez de seguir: si no se declara el servicio, el
        # build sale "bien" pero la funcion queda rota en el dispositivo, que es
        # mucho mas dificil de diagnosticar que un error aca.
        raise RuntimeError(
            f"p4a_hook: no se encontro </application> en {ruta}; la plantilla de "
            "p4a debe haber cambiado. Revisar antes de seguir."
        )

    manifiesto = manifiesto.replace("</application>", SERVICIO + "    </application>", 1)

    with open(ruta, "w", encoding="utf-8") as f:
        f.write(manifiesto)

    print(f"p4a_hook: OmrForegroundService declarado en {ruta}")  # noqa: T201
