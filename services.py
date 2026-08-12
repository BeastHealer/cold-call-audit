import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import boto3
import psycopg2
import requests
from botocore.exceptions import ClientError
from gigachat import GigaChat
from gigachat.models import Chat, Messages, MessagesRole

YANDEX_STT_URL = "https://transcribe.api.cloud.yandex.net/speech/stt/v2/longRunningRecognize"
YANDEX_OPERATION_URL = "https://operation.api.cloud.yandex.net/operations"
YANDEX_COMPLETION_URL = "https://llm.api.cloud.yandex.net/foundationModels/v1/completion"
YANDEX_STORAGE_ENDPOINT = "https://storage.yandexcloud.net"
DB_CONNECTION_RETRIES = 30
DB_CONNECTION_RETRY_DELAY_SECONDS = 2


class YandexSpeechKitError(RuntimeError):
    """Raised when Yandex SpeechKit returns an error state."""


@dataclass
class Settings:
    database_url: str
    llm_provider: str
    yandex_api_key: str
    yandex_folder_id: str
    yandex_bucket_name: str
    yandex_access_key_id: str
    yandex_secret_access_key: str
    gigachat_auth_data: str = ""
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_model: str = "GigaChat-Pro"
    yandex_model: str = "yandexgpt"

    @classmethod
    def from_env(cls) -> "Settings":
        database_url = os.getenv("DATABASE_URL", "").strip()
        llm_provider = os.getenv("LLM_PROVIDER", "gigachat").strip().lower() or "gigachat"

        yandex_api_key = os.getenv("YANDEX_API_KEY", "").strip()
        yandex_folder_id = os.getenv("YANDEX_FOLDER_ID", "").strip()
        yandex_bucket_name = os.getenv("YANDEX_BUCKET_NAME", "").strip()
        yandex_access_key_id = os.getenv("YANDEX_ACCESS_KEY_ID", "").strip()
        yandex_secret_access_key = os.getenv("YANDEX_SECRET_ACCESS_KEY", "").strip()
        yandex_model = os.getenv("YANDEX_MODEL", "yandexgpt").strip() or "yandexgpt"

        gigachat_auth_data = os.getenv("GIGACHAT_AUTH_DATA", "").strip()
        gigachat_scope = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS").strip() or "GIGACHAT_API_PERS"
        gigachat_model = os.getenv("GIGACHAT_MODEL", "GigaChat-Pro").strip() or "GigaChat-Pro"

        missing = []
        if not database_url:
            missing.append("DATABASE_URL")
        if not yandex_api_key:
            missing.append("YANDEX_API_KEY")
        if not yandex_folder_id:
            missing.append("YANDEX_FOLDER_ID")
        if not yandex_bucket_name:
            missing.append("YANDEX_BUCKET_NAME")
        if not yandex_access_key_id:
            missing.append("YANDEX_ACCESS_KEY_ID")
        if not yandex_secret_access_key:
            missing.append("YANDEX_SECRET_ACCESS_KEY")
        if llm_provider not in {"gigachat", "yandex"}:
            raise ValueError("LLM_PROVIDER must be 'gigachat' or 'yandex'")
        if llm_provider == "gigachat" and not gigachat_auth_data:
            missing.append("GIGACHAT_AUTH_DATA")
        if missing:
            raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

        return cls(
            database_url=database_url,
            llm_provider=llm_provider,
            yandex_api_key=yandex_api_key,
            yandex_folder_id=yandex_folder_id,
            yandex_bucket_name=yandex_bucket_name,
            yandex_access_key_id=yandex_access_key_id,
            yandex_secret_access_key=yandex_secret_access_key,
            gigachat_auth_data=gigachat_auth_data,
            gigachat_scope=gigachat_scope,
            gigachat_model=gigachat_model,
            yandex_model=yandex_model,
        )


def init_database(database_url: str) -> None:
    with psycopg2.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS video_audits (
                    id BIGSERIAL PRIMARY KEY,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    filename TEXT NOT NULL,
                    transcript TEXT NULL,
                    analysis TEXT NULL,
                    llm_provider TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT NULL
                );
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_video_audits_created_at
                ON video_audits (created_at DESC);
                """
            )
        connection.commit()


def init_database_with_retry(database_url: str) -> None:
    for attempt in range(1, DB_CONNECTION_RETRIES + 1):
        try:
            init_database(database_url)
            logging.info("Postgres is ready. Database schema initialized.")
            return
        except Exception as error:
            logging.warning(
                "Postgres is not ready yet (attempt %s/%s): %s",
                attempt,
                DB_CONNECTION_RETRIES,
                error,
            )
            time.sleep(DB_CONNECTION_RETRY_DELAY_SECONDS)

    raise RuntimeError("Could not initialize Postgres schema after multiple attempts.")


def save_audit_result(
    database_url: str,
    filename: str,
    transcript: Optional[str],
    analysis: Optional[str],
    llm_provider: str,
    status: str,
    error_message: Optional[str],
) -> Optional[int]:
    with psycopg2.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO video_audits (
                    filename,
                    transcript,
                    analysis,
                    llm_provider,
                    status,
                    error_message
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id;
                """,
                (
                    filename,
                    transcript,
                    analysis,
                    llm_provider,
                    status,
                    error_message,
                ),
            )
            row = cursor.fetchone()
        connection.commit()
    return int(row[0]) if row else None


def get_audit_by_id(database_url: str, audit_id: int) -> Optional[dict]:
    with psycopg2.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, created_at, filename, transcript, analysis, llm_provider, status, error_message
                FROM video_audits
                WHERE id = %s;
                """,
                (audit_id,),
            )
            row = cursor.fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "created_at": row[1],
        "filename": row[2],
        "transcript": row[3],
        "analysis": row[4],
        "llm_provider": row[5],
        "status": row[6],
        "error_message": row[7],
    }


def list_recent_audits(database_url: str, limit: int = 20) -> list[dict]:
    with psycopg2.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, created_at, filename, llm_provider, status
                FROM video_audits
                ORDER BY created_at DESC
                LIMIT %s;
                """,
                (limit,),
            )
            rows = cursor.fetchall()
    return [
        {
            "id": row[0],
            "created_at": row[1],
            "filename": row[2],
            "llm_provider": row[3],
            "status": row[4],
        }
        for row in rows
    ]


def load_audit_prompt(prompt_path: Path) -> str:
    if not prompt_path.exists():
        raise FileNotFoundError(f"Prompt file was not found: {prompt_path}")

    content = prompt_path.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Prompt file is empty: {prompt_path}")
    return content


def _audio_encoding_for_file(file_path: Path) -> str:
    extension = file_path.suffix.lower()
    mapping = {
        ".mp3": "MP3",
        ".ogg": "OGG_OPUS",
        ".opus": "OGG_OPUS",
        ".wav": "LINEAR16_PCM",
        ".flac": "FLAC",
    }
    encoding = mapping.get(extension)
    if not encoding:
        raise YandexSpeechKitError(
            f"Unsupported audio format for SpeechKit: {extension or 'unknown'}. "
            "Use mp3, ogg, wav or flac."
        )
    return encoding


def upload_to_yandex_storage(
    file_path: Path,
    bucket_name: str,
    access_key_id: str,
    secret_access_key: str,
) -> str:
    """Uploads a file to Yandex Object Storage and returns a public URI for SpeechKit."""
    session = boto3.session.Session()
    s3_client = session.client(
        service_name="s3",
        endpoint_url=YANDEX_STORAGE_ENDPOINT,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        region_name="ru-central1",
    )

    object_key = f"audio_{int(time.time())}_{file_path.name}"

    try:
        s3_client.upload_file(str(file_path), bucket_name, object_key)
    except ClientError as error:
        raise YandexSpeechKitError(f"Failed to upload to Yandex Storage: {error}") from error

    return f"{YANDEX_STORAGE_ENDPOINT}/{bucket_name}/{object_key}"


def create_yandex_transcript(audio_uri: str, api_key: str, folder_id: str, audio_encoding: str) -> str:
    """Starts async recognition in Yandex SpeechKit and returns operation id."""
    headers = {"Authorization": f"Api-Key {api_key}"}
    specification: dict = {
        "languageCode": "ru-RU",
        "model": "general",
        "audioEncoding": audio_encoding,
        "audioChannelCount": 1,
        "rawResults": False,
    }
    if audio_encoding == "LINEAR16_PCM":
        specification["sampleRateHertz"] = 16000

    payload = {
        "config": {
            "folderId": folder_id,
            "specification": specification,
        },
        "audio": {"uri": audio_uri},
    }

    response = requests.post(YANDEX_STT_URL, headers=headers, json=payload, timeout=60)
    response.raise_for_status()

    operation_id = response.json().get("id")
    if not operation_id:
        raise YandexSpeechKitError("Yandex SpeechKit did not return operation id.")
    return operation_id


def poll_yandex_transcript(operation_id: str, api_key: str, timeout_seconds: int = 3600) -> str:
    """Waits for recognition and returns a speaker-tagged transcript."""
    headers = {"Authorization": f"Api-Key {api_key}"}
    deadline = time.monotonic() + timeout_seconds
    endpoint = f"{YANDEX_OPERATION_URL}/{operation_id}"

    while time.monotonic() < deadline:
        response = requests.get(endpoint, headers=headers, timeout=60)
        response.raise_for_status()
        result = response.json()

        if result.get("done"):
            chunks = result.get("response", {}).get("chunks", [])
            if not chunks:
                raise YandexSpeechKitError("Yandex SpeechKit returned empty transcript.")

            transcript_lines: list[str] = []
            for chunk in chunks:
                channel_tag = chunk.get("channelTag", "0")
                try:
                    speaker_idx = int(channel_tag) + 1
                except (TypeError, ValueError):
                    speaker_idx = 1
                speaker = f"Спикер {speaker_idx}"

                alternatives = chunk.get("alternatives", [])
                if not alternatives:
                    continue
                text = (alternatives[0].get("text") or "").strip()
                if text:
                    transcript_lines.append(f"{speaker}: {text}")

            if not transcript_lines:
                raise YandexSpeechKitError("Yandex SpeechKit returned empty transcript.")
            return "\n".join(transcript_lines)

        if "error" in result:
            error_msg = result.get("error", {}).get("message", "Unknown error")
            raise YandexSpeechKitError(f"Yandex SpeechKit error: {error_msg}")

        time.sleep(5)

    raise TimeoutError("Timed out while waiting for Yandex SpeechKit transcription.")


def transcribe_media(file_path: Path, settings: Settings) -> str:
    """Full STT cycle via Yandex SpeechKit + Object Storage."""
    audio_encoding = _audio_encoding_for_file(file_path)
    audio_uri = upload_to_yandex_storage(
        file_path=file_path,
        bucket_name=settings.yandex_bucket_name,
        access_key_id=settings.yandex_access_key_id,
        secret_access_key=settings.yandex_secret_access_key,
    )
    operation_id = create_yandex_transcript(
        audio_uri=audio_uri,
        api_key=settings.yandex_api_key,
        folder_id=settings.yandex_folder_id,
        audio_encoding=audio_encoding,
    )
    return poll_yandex_transcript(operation_id=operation_id, api_key=settings.yandex_api_key)


def analyze_with_gigachat(transcript: str, audit_prompt: str, settings: Settings) -> str:
    with GigaChat(
        credentials=settings.gigachat_auth_data,
        scope=settings.gigachat_scope,
        model=settings.gigachat_model,
        verify_ssl_certs=False,
    ) as client:
        payload = Chat(
            messages=[
                Messages(
                    role=MessagesRole.SYSTEM,
                    content=(
                        "Ты — строгий РОП. Аудируешь холодный B2B-звонок. "
                        "Следуй правилам из архитектурного документа точно, без воды и смягчений."
                    ),
                ),
                Messages(
                    role=MessagesRole.USER,
                    content=f"{audit_prompt}\n\n<transcript>\n{transcript}\n</transcript>",
                ),
            ],
            temperature=0.1,
            max_tokens=2048,
        )
        response = client.chat(payload)
        result = (response.choices[0].message.content or "").strip()

    if not result:
        raise RuntimeError("GigaChat returned empty analysis.")
    return result


def analyze_with_yandexgpt(transcript: str, audit_prompt: str, settings: Settings) -> str:
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Api-Key {settings.yandex_api_key}",
    }
    payload = {
        "modelUri": f"gpt://{settings.yandex_folder_id}/{settings.yandex_model}/latest",
        "completionOptions": {
            "stream": False,
            "temperature": 0.1,
            "maxTokens": 2000,
        },
        "messages": [
            {
                "role": "system",
                "text": (
                    "Ты — строгий РОП. Аудируешь холодный B2B-звонок. "
                    "Следуй правилам из архитектурного документа точно, без воды и смягчений."
                ),
            },
            {
                "role": "user",
                "text": f"{audit_prompt}\n\n<transcript>\n{transcript}\n</transcript>",
            },
        ],
    }

    response = requests.post(YANDEX_COMPLETION_URL, headers=headers, json=payload, timeout=120)
    response.raise_for_status()

    result = (
        response.json()
        .get("result", {})
        .get("alternatives", [{}])[0]
        .get("message", {})
        .get("text", "")
    )
    result = (result or "").strip()

    if not result:
        raise RuntimeError("YandexGPT returned empty analysis.")
    return result


def analyze_transcript(transcript: str, audit_prompt: str, settings: Settings) -> str:
    if settings.llm_provider == "gigachat":
        return analyze_with_gigachat(transcript, audit_prompt, settings)
    if settings.llm_provider == "yandex":
        return analyze_with_yandexgpt(transcript, audit_prompt, settings)
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider}")
