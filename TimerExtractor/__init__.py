import os
import json
import logging
import fitz  # PyMuPDF
import azure.functions as func
from azure.storage.blob import BlobServiceClient
from azure.cosmos import CosmosClient
from openai import AzureOpenAI

def main(mytimer: func.TimerRequest) -> None:
    logging.info('--- Iniciando proceso de extracción con limpieza de archivos ---')

    connection_string = "DefaultEndpointsProtocol=https;AccountName=concesionesrepo;AccountKey=VbSA6v4kUpHqTi1qm1w3FbdImlcWlobZgASDBX/PGs+cPe2HxJcYYjSUwweIJUb6wPL9Era8I76i+ASt0gx+eA==;EndpointSuffix=core.windows.net"
    container_name = "concesiones-documents-container"

    try:
        blob_service_client = BlobServiceClient.from_connection_string(connection_string)
        container_client = blob_service_client.get_container_client(container_name)
        
        cosmos_client = CosmosClient(os.environ["COSMOS_DB_URI"], os.environ["COSMOS_DB_KEY"])
        container_db = cosmos_client.get_database_client("ImoveqrooDB").get_container_client("ExpedientesExtraidos")
        
        ai_client = AzureOpenAI(
            api_key=os.environ["AZURE_OPENAI_KEY"],
            api_version="2024-02-15-preview",
            azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"]
        )

        # 1. Listar solo Blobs en la raíz (evita entrar a carpetas de forma recursiva por ahora)
        blobs = list(container_client.list_blobs())
        
        for blob in blobs:
            # Solo procesar archivos PDF que NO estén ya en la carpeta Procesados o corrupt
            if blob.name.lower().endswith('.pdf') and "/" not in blob.name:
                logging.info(f"Procesando archivo nuevo: {blob.name}")
                
                blob_client_original = container_client.get_blob_client(blob.name)
                pdf_data = blob_client_original.download_blob().readall()
                
                # Lectura de PDF
                doc = fitz.open(stream=pdf_data, filetype="pdf")
                texto_completo = "".join([page.get_text() for page in doc])
                doc.close()

                # Análisis con GPT-4o
                response = ai_client.chat.completions.create(
                    model="gpt-4o",
                    messages=[
                        {"role": "system", "content": "Extrae los datos del título de concesión en JSON. Prioriza la 'Fe de Erratas' si existe."},
                        {"role": "user", "content": f"Texto: {texto_completo[:15000]}"}
                    ],
                    response_format={"type": "json_object"}
                )

                # Guardar en Cosmos DB
                resultado_json = json.loads(response.choices[0].message.content)
                resultado_json['id'] = blob.name.replace(" ", "_")
                resultado_json['source_file'] = blob.name
                
                container_db.upsert_item(resultado_json)
                logging.info(f"Datos de '{blob.name}' guardados en Cosmos DB.")

                # --- LÓGICA DE MOVIMIENTO A 'Procesados/' ---
                new_blob_name = f"Procesados/{blob.name}"
                new_blob_client = container_client.get_blob_client(new_blob_name)
                
                # Iniciar copia
                new_blob_client.start_copy_from_url(blob_client_original.url)
                # Eliminar original
                blob_client_original.delete_blob()
                
                logging.info(f"Archivo movido exitosamente a: {new_blob_name}")

    except Exception as e:
        logging.error(f"ERROR CRÍTICO: {e}")

    logging.info('--- Fin del ciclo de ejecución ---')