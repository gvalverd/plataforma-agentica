"""Resolución de secretos con referencias independientes de la nube.

    env:NOMBRE                                   variable de entorno
    aws:mi/secreto[#campo]                       AWS Secrets Manager
    gcp:projects/p/secrets/s/versions/latest     Google Secret Manager
    azure:https://mi-vault.vault.azure.net/nombre   Azure Key Vault
    literal                                      cualquier otro texto se devuelve tal cual

Los SDK de cada nube se importan solo si se usan (extras `aws`, `gcp`, `azure`).
"""
from __future__ import annotations

import functools
import json
import os


class SecretoNoEncontrado(KeyError):
    pass


@functools.lru_cache(maxsize=256)
def resolver_secreto(ref: str | None) -> str | None:
    if ref is None:
        return None
    esquema, _, resto = ref.partition(":")
    if not resto or esquema not in ("env", "aws", "gcp", "azure", "databricks"):
        return ref
    if esquema == "env":
        if resto not in os.environ:
            raise SecretoNoEncontrado(f"Falta la variable de entorno {resto}")
        return os.environ[resto]
    if esquema == "aws":
        return _aws(resto)
    if esquema == "gcp":
        return _gcp(resto)
    if esquema == "databricks":
        return _databricks(resto)
    return _azure(resto)


def _aws(ref: str) -> str:
    import boto3
    ident, _, campo = ref.partition("#")
    valor = boto3.client("secretsmanager").get_secret_value(SecretId=ident)["SecretString"]
    return json.loads(valor)[campo] if campo else valor


def _gcp(ruta: str) -> str:
    from google.cloud import secretmanager
    cliente = secretmanager.SecretManagerServiceClient()
    return cliente.access_secret_version(name=ruta).payload.data.decode("utf-8")


def _azure(url: str) -> str:
    from azure.identity import DefaultAzureCredential
    from azure.keyvault.secrets import SecretClient
    vault, _, nombre = url.rstrip("/").rpartition("/")
    return SecretClient(vault_url=vault, credential=DefaultAzureCredential()).get_secret(nombre).value


def _databricks(perfil: str) -> str:
    """Token personal (PAT) de un perfil de ~/.databrickscfg; solo para uso local."""
    import configparser
    c = configparser.ConfigParser()
    c.read(os.environ.get("DATABRICKS_CONFIG_FILE", os.path.expanduser("~/.databrickscfg")))
    if perfil not in c or not c[perfil].get("token"):
        raise SecretoNoEncontrado(f"El perfil {perfil} no tiene token en ~/.databrickscfg")
    return c[perfil]["token"]
