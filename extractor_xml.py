import xml.etree.ElementTree as ET
import json
import sys

def extraer_datos(ruta_archivo):
    print(f"Leyendo el archivo: {ruta_archivo}...")
    
    # Parseamos el archivo XML
    try:
        tree = ET.parse(ruta_archivo)
        root = tree.getroot()
    except Exception as e:
        print(f"Error al leer el archivo XML: {e}")
        return

    datos_extraidos = {
        "archivo": ruta_archivo,
        "compases": []
    }

    # Buscamos todas las partes (instrumentos/voces)
    for part in root.findall('.//part'):
        part_id = part.get('id')
        
        # Iteramos sobre cada compás (measure)
        for measure in part.findall('.//measure'):
            numero_compas = measure.get('number')
            
            # Buscamos si hay datos de impresión/coordenadas
            print_tag = measure.find('.//print')
            coordenadas = {}
            if print_tag is not None:
                # Capturamos atributos como default-x o default-y si existen
                coordenadas['x'] = print_tag.get('default-x', 'N/A')
                coordenadas['y'] = print_tag.get('default-y', 'N/A')
            
            # Contamos cuántas notas tiene el compás
            notas = measure.findall('.//note')
            
            # Guardamos los datos de este compás
            datos_compas = {
                "part_id": part_id,
                "compas": numero_compas,
                "cantidad_notas": len(notas),
                "coordenadas": coordenadas if coordenadas else "No hay datos de layout en este compás"
            }
            
            datos_extraidos["compases"].append(datos_compas)

    # Guardamos todo en un JSON
    nombre_salida = 'output_datos.json'
    with open(nombre_salida, 'w', encoding='utf-8') as f:
        json.dump(datos_extraidos, f, indent=4)
        
    print(f"¡Listo! Se extrajeron {len(datos_extraidos['compases'])} compases.")
    print(f"Datos guardados en: {nombre_salida}")

if __name__ == "__main__":
    if len(sys.argv) > 1:
        extraer_datos(sys.argv[1])
    else:
        print("Error: Me tenés que pasar la ruta de tu archivo .musicxml")
        print("Ejemplo: python extractor_xml.py mi_partitura.musicxml")