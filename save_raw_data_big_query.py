import json
import os
import uuid
from datetime import datetime, timezone
from dotenv import load_dotenv
from google.cloud import bigquery, storage
from google.cloud.exceptions import NotFound

load_dotenv()


def get_latest_blob(storage_client: storage.Client, bucket_name: str, prefix: str = "recently_played/"):
    """Busca o arquivo JSON mais recente dentro do prefixo especificado no bucket."""
    blobs = list(storage_client.list_blobs(bucket_name, prefix=prefix))
    json_blobs = [b for b in blobs if b.name.endswith(".json")]

    if not json_blobs:
        raise FileNotFoundError(f"Nenhum arquivo .json encontrado em gs://{bucket_name}/{prefix}")

    # Ordena pela data de criação no GCS e retorna o último
    latest_blob = max(json_blobs, key=lambda b: b.time_created)
    return latest_blob


def ensure_dataset_and_table(bq_client: bigquery.Client, table_ref: str) -> bigquery.Table:
    """Garante que o dataset e a tabela raw existam com o schema e particionamento corretos."""
    project_id, dataset_id, _ = table_ref.split(".")
    dataset_ref = f"{project_id}.{dataset_id}"

    try:
        bq_client.get_dataset(dataset_ref)
    except NotFound:
        dataset = bigquery.Dataset(dataset_ref)
        dataset.location = "US"  # Ajuste para a mesma região do seu bucket (ex: us-central1 ou US)
        bq_client.create_dataset(dataset)
        print(f"Dataset criado: {dataset_ref}")

    schema = [
        bigquery.SchemaField("ingestion_id", "STRING", mode="REQUIRED", description="UUID único da carga"),
        bigquery.SchemaField("extracted_at", "TIMESTAMP", mode="REQUIRED", description="Data/hora em que o arquivo foi criado no GCS"),
        bigquery.SchemaField("loaded_at", "TIMESTAMP", mode="REQUIRED", description="Data/hora da ingestão no BigQuery"),
        bigquery.SchemaField("source_file", "STRING", mode="REQUIRED", description="URI completa do arquivo no GCS"),
        bigquery.SchemaField("item_count", "INTEGER", mode="NULLABLE", description="Quantidade de faixas no payload"),
        bigquery.SchemaField("raw_payload", "JSON", mode="REQUIRED", description="JSON bruto retornado pela API do Spotify"),
    ]

    try:
        return bq_client.get_table(table_ref)
    except NotFound:
        table = bigquery.Table(table_ref, schema=schema)
        table.time_partitioning = bigquery.TimePartitioning(
            type_=bigquery.TimePartitioningType.DAY,
            field="extracted_at",
        )
        created_table = bq_client.create_table(table)
        print(f"Tabela criada: {table_ref}")
        return created_table


def file_already_loaded(bq_client: bigquery.Client, table_ref: str, source_uri: str) -> bool:
    """Evita duplicidade caso o script rode duas vezes para o mesmo arquivo."""
    query = f"""
        SELECT COUNT(1) AS total
        FROM `{table_ref}`
        WHERE source_file = @source_uri
    """
    job_config = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("source_uri", "STRING", source_uri)]
    )
    result = list(bq_client.query(query, job_config=job_config).result())
    return result[0].total > 0


def load_latest_json_to_bq() -> None:
    project_id = os.getenv("GCP_PROJECT_ID")
    bucket_name = os.getenv("GCS_BUCKET_NAME")
    dataset_id = os.getenv("BQ_DATASET_ID", "bronze")
    table_id = os.getenv("BQ_TABLE_ID", "spotify_recently_played")
    table_ref = f"{project_id}.{dataset_id}.{table_id}"

    storage_client = storage.Client(project=project_id)
    bq_client = bigquery.Client(project=project_id)

    # 1. Localiza o arquivo mais recente no GCS
    latest_blob = get_latest_blob(storage_client, bucket_name)
    source_uri = f"gs://{bucket_name}/{latest_blob.name}"
    print(f"Arquivo mais recente encontrado: {source_uri}")

    # 2. Garante a estrutura no BigQuery e verifica idempotência
    ensure_dataset_and_table(bq_client, table_ref)

    if file_already_loaded(bq_client, table_ref, source_uri):
        print(f"Arquivo já carregado anteriormente. Carga ignorada para evitar duplicidade.")
        return

    # 3. Lê o conteúdo e monta a linha com metadados
    raw_content = json.loads(latest_blob.download_as_text(encoding="utf-8"))
    row_to_insert = {
        "ingestion_id": str(uuid.uuid4()),
        "extracted_at": latest_blob.time_created.isoformat(),
        "loaded_at": datetime.now(timezone.utc).isoformat(),
        "source_file": source_uri,
        "item_count": len(raw_content.get("items", [])),
        "raw_payload": raw_content,
    }

    # 4. Executa o Batch Load (gratuito no BigQuery)
    job_config = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
    )
    load_job = bq_client.load_table_from_json([row_to_insert], table_ref, job_config=job_config)
    load_job.result()  # Aguarda a conclusão do job

    print(f"Sucesso! {row_to_insert['item_count']} faixas carregadas em {table_ref} (ID: {row_to_insert['ingestion_id']}).")


if __name__ == "__main__":
    load_latest_json_to_bq()