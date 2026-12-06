"""Almacén de artefactos (informes de ejecución, documentación) en local o en la nube.

    local       destino: carpeta
    s3          destino: s3://bucket/prefijo
    gcs         destino: gs://bucket/prefijo
    azure_blob  destino: https://cuenta.blob.core.windows.net/contenedor/prefijo
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from ..config import ArtefactosCfg


class Artefactos:
    def __init__(self, cfg: ArtefactosCfg):
        self.cfg = cfg

    def guardar(self, nombre: str, contenido: str, tipo: str = "text/markdown") -> str:
        """Guarda y devuelve la ubicación (ruta o URI)."""
        t, destino = self.cfg.tipo, self.cfg.destino.rstrip("/")
        datos = contenido.encode("utf-8")
        if t == "local":
            p = Path(destino) / nombre
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(datos)
            return str(p)
        u = urlparse(destino)
        clave = f"{u.path.strip('/')}/{nombre}".strip("/")
        if t == "s3":
            import boto3
            boto3.client("s3").put_object(Bucket=u.netloc, Key=clave, Body=datos, ContentType=tipo)
            return f"s3://{u.netloc}/{clave}"
        if t == "gcs":
            from google.cloud import storage
            storage.Client().bucket(u.netloc).blob(clave).upload_from_string(datos, content_type=tipo)
            return f"gs://{u.netloc}/{clave}"
        if t == "azure_blob":
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import BlobServiceClient
            contenedor, _, prefijo = u.path.strip("/").partition("/")
            ruta = f"{prefijo}/{nombre}".strip("/")
            svc = BlobServiceClient(f"{u.scheme}://{u.netloc}", credential=DefaultAzureCredential())
            svc.get_blob_client(contenedor, ruta).upload_blob(datos, overwrite=True)
            return f"{destino}/{nombre}"
        raise ValueError(f"Tipo de artefactos desconocido: {t}")
