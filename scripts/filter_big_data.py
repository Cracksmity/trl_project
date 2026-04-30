import pandas as pd
import time
import os

def filter_massive_csv(
    input_file="C:/ruta/a/tu/archivo_gigante_10GB.csv", 
    output_file="C:/ruta/a/tu/archivo_filtrado_pequeno.csv",
    start_date="2023-01-01",
    end_date="2024-01-01",
    timestamp_column="timestamp"
):
    """
    Lee un archivo CSV gigantesco pedazo por pedazo (chunks) sin colapsar la Memoria RAM.
    Filtra los datos por un rango de fechas y los guarda en un nuevo archivo pequeño y manejable.
    """
    
    print(f"🚀 Iniciando el procesado filtrado de: {input_file}...")
    print(f"Filtro aplicado -> Desde: {start_date} | Hasta: {end_date}")
    
    # Abrir el archivo de salida preparado para escritura
    first_chunk = True
    total_rows_kept = 0
    start_time = time.time()
    
    try:
        # chunkSize=500_000 significa que cargará medio millón de filas a la vez a la RAM,
        # lo procesará, escribirá al disco, limpiará la RAM, y tomará el siguiente medio millón.
        chunk_iter = pd.read_csv(input_file, chunksize=500_000)
        
        for i, chunk in enumerate(chunk_iter):
            print(f"Procesando bloque {i+1}...")
            
            # Asegurar que la columna de fecha sea entendida como tiempo
            try:
                # Usar to_datetime es seguro, pero puede variar si tu CSV usa Unix time. 
                # Si es un número (Unix Timestamp) usa unit='s' o unit='ms'
                if pd.api.types.is_numeric_dtype(chunk[timestamp_column]):
                    # Revisa si tus datos son milisegundos (13 digitos) o segundos (10 digitos)
                    # Asumiremos milisegundos que es el estandar de Binance:
                    chunk['datetime'] = pd.to_datetime(chunk[timestamp_column], unit='ms')
                else:
                    chunk['datetime'] = pd.to_datetime(chunk[timestamp_column])
            except Exception as e:
                print(f"Error procesando la columna de fechas: {e}")
                return

            # Filtrar el chunk en memoria
            filtered_chunk = chunk[(chunk['datetime'] >= start_date) & (chunk['datetime'] <= end_date)]
            
            # Quitar la columna temporal extraída si no la quieres guardar
            filtered_chunk = filtered_chunk.drop(columns=['datetime'])
            
            if not filtered_chunk.empty:
                # Si es el primer pedazo, guardar guardando las Cabeceras (Mode 'w')
                if first_chunk:
                    filtered_chunk.to_csv(output_file, index=False, mode='w')
                    first_chunk = False
                # Si no, ir adjuntando al archivo creado sin cabeceras (Mode 'a' = append)
                else:
                    filtered_chunk.to_csv(output_file, index=False, mode='a', header=False)
                    
                total_rows_kept += len(filtered_chunk)
                
    except FileNotFoundError:
        print(f"❌ ERROR: No pude encontrar el archivo gigante en la ruta: {input_file}")
        print("Por favor ajusta la ruta del 'input_file' en el script.")
        return

    end_time = time.time()
    print("-" * 50)
    print(f"✅ ¡Filtrado Completado en {round(end_time - start_time, 2)} Segundos!")
    print(f"💾 Se logró comprimir la información a {total_rows_kept} filas útiles.")
    print(f"📁 Tu archivo ligero está listo en: {output_file}")


if __name__ == "__main__":
    # --- ⚙️ CONFIGURA AQUÍ TUS RUTAS Y FECHAS ⚙️ ---
    
    # 1. Pon la ruta absoluta de donde tienes tu archivo de 10GB de Binance (o similar)
    ARCHIVO_GIGANTE = r"C:\ruta\a\tu\descargas\binance_datos_10gb.csv"
    
    # 2. Pon la ruta de donde quieres que aparezca el CSV chiquito
    ARCHIVO_DESTINO = r"D:\Rafitauni5\Ingenieria de Software\TRL Antigravity\trl_project\data\dataset_2023_limpio.csv"
    
    # 3. Elige qué columnas tiene tu archivo para las fechas
    # (Usualmente en Binance la columna se llama "open_time" o "timestamp")
    NOMBRE_DE_COLUMNA_FECHA = "timestamp" 
    
    # 4. Rango de Fechas a extraer
    FECHA_INICIO = "2023-01-01"
    FECHA_FIN = "2023-12-31"

    print("⚠️ IMPORTANTE: Recuerda actualizar las variables en el script con la ubicación real de tu archivo antes de correrlo.")
    
    # Descomenta la siguiente línea y ejecuta el script (python filter_big_data.py) cuando hayas puesto la ruta real arriba:
    # filter_massive_csv(ARCHIVO_GIGANTE, ARCHIVO_DESTINO, FECHA_INICIO, FECHA_FIN, NOMBRE_DE_COLUMNA_FECHA)
