import json
import os
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from google.cloud import storage

# Lê o arquivo .env e injeta as variáveis no ambiente do sistema
load_dotenv()

# Busca os valores usando o módulo 'os'
client_id = os.getenv("CLIENT_ID")
client_secret = os.getenv("CLIENT_SECRET")
redirect_uri = os.getenv("REDIRECT_URI")
project_id = os.getenv("PROJECT_ID")

output_dir = Path("data/raw")

def extract_recent_tracks(limit: int = 50) -> str:
    sp = spotipy.Spotify(auth_manager=SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope="user-read-recently-played",
        cache_path='.spotify_cache'
    ))

    # 1. Busca o payload bruto completo na API
    recent_tracks = sp.current_user_recently_played(limit=limit)

    # 2. Garante que a pasta data/raw exista - Funciona apenas localmente, desnecessário no GCP
    #output_dir = Path("data/raw")
    #output_dir.mkdir(parents=True, exist_ok=True)

    # 3. Gera um nome único com timestamp (ex: recent_tracks_20261117_215300.json)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    file_name = f"recent_tracks_{timestamp}.json"


    print(f"Extração concluída: {file_name}")
    return (file_name, recent_tracks)

def send_recent_tracks_to_gcs(data: dict, bucket_name: str, destination_blob_name: str):
    
    # Inicializa o cliente do GCS
    storage_client = storage.Client()

    # Obtém o bucket
    bucket = storage_client.bucket(bucket_name)

    # Cria um blob no bucket
    blob = bucket.blob(destination_blob_name)

    # Converte o dicionário para JSON e envia para o GCS
    blob.upload_from_string(json.dumps(data), content_type='application/json')

if __name__ == "__main__":
    file_name, recent_tracks = extract_recent_tracks()
    print(f"Enviando dados para o GCS: {file_name}")
    send_recent_tracks_to_gcs(recent_tracks, "matheuspsergio-spotify-raw-dev", file_name)