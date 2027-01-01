#!/usr/bin/env python3
"""Validate the production-only ConfigMap/Secret contract for Afterstage."""

from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONFIGMAP = ROOT / "deploy/k3s/configmap.yaml"
PRODUCTION_OVERLAY = ROOT / "deploy/afterstage/kustomization.yaml"
FLUX_BOOTSTRAP = ROOT / "deploy/flux/bootstrap.yaml"
FLUX_RESOURCES = ROOT / "deploy/flux/kustomization.yaml"
FLUX_KUSTOMIZATIONS = ROOT / "deploy/flux/afterstage-kustomizations.yaml"
BACKEND = ROOT / "deploy/k3s/backend.yaml"
SECRET = ROOT / "deploy/k3s/secret.example.yaml"
CLOUDFLARED_SECRET = ROOT / "deploy/k3s/cloudflared-secret.example.yaml"
MEDIA_SCANNER = ROOT / "deploy/afterstage/media-scanner.yaml"
MINIO_OVERLAY = ROOT / "deploy/afterstage/minio-storage/kustomization.yaml"
MINIO_STORAGE = ROOT / "deploy/afterstage/minio-storage/storage.yaml"
MINIO_BOOTSTRAP = ROOT / "deploy/afterstage/minio-storage/bootstrap.yaml"
MINIO_TUNNEL = ROOT / "deploy/afterstage/minio-storage/tls-endpoint.yaml"
MINIO_README = ROOT / "deploy/afterstage/minio-storage/README.md"

PLACEHOLDER = re.compile(
    r"(REEMPLAZAR|REPLACE|EXAMPLE|EJEMPLO|CHANGE[-_ ]?ME|CLUSTER\.EXAMPLE|USUARIO|PASSWORD|TOKEN_DEL_TUNEL)",
    re.IGNORECASE,
)
SENSITIVE_KEY = re.compile(
    r"(PASSWORD|PASSWD|TOKEN|SECRET|PRIVATE_KEY|CERTIFICATE|PEM|API_KEY|CREDENTIAL|MONGODB_URI)",
    re.IGNORECASE,
)


def fail(message: str) -> None:
    raise ValueError(message)


def mapping(path: Path, marker: str) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        start = lines.index(marker)
    except ValueError as error:
        fail(f"{path}: falta {marker}")
        raise AssertionError from error

    values: dict[str, str] = {}
    for line in lines[start + 1 :]:
        if line and not line.startswith(" "):
            break
        match = re.match(r"^\s{2}([A-Za-z0-9_.-]+):(?:\s*(.*))?$", line)
        if match:
            values[match.group(1)] = (match.group(2) or "").strip().strip('"').strip("'")
    return values


def require(path: Path, text: str, needle: str) -> None:
    if needle not in text:
        fail(f"{path}: falta {needle}")


def validate() -> None:
    config_text = CONFIGMAP.read_text(encoding="utf-8")
    require(CONFIGMAP, config_text, "name: afterstage-config")
    require(CONFIGMAP, config_text, "namespace: afterstage")
    config = mapping(CONFIGMAP, "data:")
    expected_config = {
        "NODE_ENV": "production",
        "MONGODB_DB": "afterstage",
        "PUBLIC_BASE_URL": "https://afterstage.ar",
        "CORS_ORIGINS": "https://afterstage.ar",
        "PUBLIC_INCLUDE_DEMO_DATA": "false",
        "META_INSTAGRAM_APP_ID": "1682503186884890",
        "META_INSTAGRAM_REDIRECT_URI": "https://afterstage.ar/api/integrations/instagram/callback",
    }
    for key, expected in expected_config.items():
        if config.get(key) != expected:
            fail(f"{CONFIGMAP}: {key} debe ser {expected!r}")
    if config.get("MEDIA_MAX_MULTIPART_OBJECT_BYTES") != "209715200":
        fail(f"{CONFIGMAP}: el máximo multipart de producción debe ser 209715200 bytes")
    if config.get("MEDIA_SCANNER_URL") != "":
        fail(f"{CONFIGMAP}: MEDIA_SCANNER_URL debe permanecer vacío mientras la feature está apagada")
    sensitive_config = sorted(key for key in config if SENSITIVE_KEY.search(key))
    if sensitive_config:
        fail(f"{CONFIGMAP}: claves sensibles en ConfigMap: {', '.join(sensitive_config)}")
    if any("mongodb+srv://" in value or "@" in value for value in config.values()):
        fail(f"{CONFIGMAP}: no se permiten URIs o credenciales Mongo")
    overlay_text = PRODUCTION_OVERLAY.read_text(encoding="utf-8")
    require(PRODUCTION_OVERLAY, overlay_text, "path: /data/MONGODB_DB")
    require(PRODUCTION_OVERLAY, overlay_text, "value: medio_under")

    flux_bootstrap_text = FLUX_BOOTSTRAP.read_text(encoding="utf-8")
    require(FLUX_BOOTSTRAP, flux_bootstrap_text, "url: https://github.com/Afterstage-media/ci-cd.git")
    require(FLUX_BOOTSTRAP, flux_bootstrap_text, "name: afterstage-flux")
    flux_resources_text = FLUX_RESOURCES.read_text(encoding="utf-8")
    require(FLUX_RESOURCES, flux_resources_text, "afterstage-sources.yaml")
    require(FLUX_RESOURCES, flux_resources_text, "afterstage-kustomizations.yaml")
    flux_kustomizations_text = FLUX_KUSTOMIZATIONS.read_text(encoding="utf-8")
    require(FLUX_KUSTOMIZATIONS, flux_kustomizations_text, "provider: sops")
    require(FLUX_KUSTOMIZATIONS, flux_kustomizations_text, "name: afterstage-sops-age")
    require(FLUX_KUSTOMIZATIONS, flux_kustomizations_text, "name: afterstage-secrets")

    secret_text = SECRET.read_text(encoding="utf-8")
    require(SECRET, secret_text, "name: afterstage-secrets")
    secret = mapping(SECRET, "stringData:")
    for key in ("JWT_SECRET", "MONGODB_URI"):
        if key not in secret or not secret[key]:
            fail(f"{SECRET}: falta la clave requerida {key}")
    if "CLOUDFLARE_TUNNEL_TOKEN" in secret:
        fail(f"{SECRET}: el token de Cloudflare debe estar separado")
    for path, name, key in ((CLOUDFLARED_SECRET, "afterstage-cloudflared", "TUNNEL_TOKEN"),):
        text = path.read_text(encoding="utf-8")
        require(path, text, f"name: {name}")
        values = mapping(path, "stringData:")
        if not values.get(key):
            fail(f"{path}: falta la clave {key}")
        if not PLACEHOLDER.search(values[key]):
            fail(f"{path}: el ejemplo no puede contener un valor real")
    for path, values in ((SECRET, secret), (CLOUDFLARED_SECRET, mapping(CLOUDFLARED_SECRET, "stringData:"))):
        for key, value in values.items():
            if value and not PLACEHOLDER.search(value):
                fail(f"{path}: el ejemplo contiene un valor no-placeholder en {key}")

    backend_text = BACKEND.read_text(encoding="utf-8")
    if "secretRef:" in backend_text:
        fail(f"{BACKEND}: no se permite inyectar el Secret completo con envFrom")
    for key in (
        "JWT_SECRET",
        "JWT_SIGNING_KEY",
        "TURNSTILE_SECRET_KEY",
        "MONGODB_URI",
        "META_TOKEN_ENCRYPTION_KEY",
        "SMTP_PASS",
    ):
        if f"key: {key}" not in backend_text:
            fail(f"{BACKEND}: falta referencia explícita a {key}")
    if "CLOUDFLARE_TUNNEL_TOKEN" in backend_text:
        fail(f"{BACKEND}: el backend no debe recibir el token del túnel")
    for path in (BACKEND, ROOT / "deploy/afterstage/cloudflared.yaml"):
        text = path.read_text(encoding="utf-8")
        require(path, text, "reloader.stakater.com")

    scanner_text = MEDIA_SCANNER.read_text(encoding="utf-8")
    if scanner_text.count("replicas: 0") != 2:
        fail(f"{MEDIA_SCANNER}: ClamAV y media-scanner deben permanecer en cero réplicas")
    for setting in (
        "type: ClusterIP",
        'CLAMD_CONF_StreamMaxLength, value: "209715200"',
        'CLAMD_CONF_MaxFileSize, value: "209715200"',
        'CLAMD_CONF_MaxScanSize, value: "419430400"',
        'CLAMD_CONF_MaxScanTime, value: "600000"',
        'CLAMD_CONF_ReadTimeout, value: "600"',
        'FRESHCLAM_CHECKS, value: "4"',
        'MEDIA_SCANNER_MAX_BYTES, value: "209715200"',
        'MEDIA_SCANNER_TIMEOUT_SECONDS, value: "600"',
        'MEDIA_SCANNER_MAX_SIGNATURE_AGE_SECONDS, value: "604800"',
        "path: /health",
    ):
        require(MEDIA_SCANNER, scanner_text, setting)
    if "kind: Ingress" in scanner_text:
        fail(f"{MEDIA_SCANNER}: el scanner privado no debe publicar Ingress")

    # The S3 option must remain isolated and inactive in this PR. Validate the
    # rendered source contract without reading or requiring any SOPS payload.
    minio_overlay_text = MINIO_OVERLAY.read_text(encoding="utf-8")
    minio_storage_text = MINIO_STORAGE.read_text(encoding="utf-8")
    minio_bootstrap_text = MINIO_BOOTSTRAP.read_text(encoding="utf-8")
    minio_tunnel_text = MINIO_TUNNEL.read_text(encoding="utf-8")
    if "minio-storage" in overlay_text or "minio-storage" in flux_kustomizations_text:
        fail(f"{PRODUCTION_OVERLAY}: MinIO opt-in overlay must remain outside the live Flux path")
    if "replicas: 0" not in minio_storage_text or "replicas: 0" not in minio_tunnel_text:
        fail(f"{MINIO_STORAGE}: MinIO and TLS tunnel must be disabled by default")
    if "suspend: true" not in minio_bootstrap_text:
        fail(f"{MINIO_BOOTSTRAP}: bucket bootstrap must be suspended by default")
    for path, text in ((MINIO_STORAGE, minio_storage_text), (MINIO_BOOTSTRAP, minio_bootstrap_text)):
        if not re.search(r"image:\s+[^\s]+@sha256:[0-9a-f]{64}", text):
            fail(f"{path}: images must be pinned by immutable digest")
        if "REPLACE_WITH" in text or "latest" in text:
            fail(f"{path}: unresolved image or floating tag")
    for key in (
        "MINIO_ROOT_USER",
        "MINIO_ROOT_PASSWORD",
        "AFTERSTAGE_S3_ACCESS_KEY",
        "AFTERSTAGE_S3_SECRET_KEY",
    ):
        require(MINIO_BOOTSTRAP, minio_bootstrap_text, f"key: {key}")
    for setting in ("storage: 8Gi", "type: ClusterIP"):
        require(MINIO_STORAGE if setting in minio_storage_text else MINIO_BOOTSTRAP,
                minio_storage_text + minio_bootstrap_text, setting)
    for setting in ("--size 7GiB", "mc anonymous set none"):
        require(MINIO_BOOTSTRAP, minio_bootstrap_text, setting)
    for setting in (
        "MINIO_API_CORS_ALLOW_ORIGIN",
        "value: https://afterstage.ar",
        "MINIO_API_STALE_UPLOADS_EXPIRY",
        "value: 24h",
    ):
        require(MINIO_STORAGE, minio_storage_text, setting)
    for setting in ("--expire-days 1 --prefix staging/", "--expire-days 7 --prefix private/quarantine/"):
        require(MINIO_BOOTSTRAP, minio_bootstrap_text, setting)
    require(MINIO_README, MINIO_README.read_text(encoding="utf-8"), "media-upload.afterstage.ar")
    if "mc cors set" in minio_bootstrap_text:
        fail(f"{MINIO_BOOTSTRAP}: community MinIO does not implement bucket CORS APIs")
    backup_text = (ROOT / "deploy/afterstage/minio-storage/backup.yaml").read_text(encoding="utf-8")
    if "kind: CronJob" not in backup_text or "suspend: true" not in backup_text:
        fail("MinIO backup CronJob must remain suspended until a target is verified")
    for key in (
        "AFTERSTAGE_S3_BACKUP_ACCESS_KEY",
        "AFTERSTAGE_S3_BACKUP_SECRET_KEY",
        "BACKUP_S3_ENDPOINT",
        "BACKUP_S3_BUCKET",
        "BACKUP_S3_ACCESS_KEY",
        "BACKUP_S3_SECRET_KEY",
    ):
        require(ROOT / "deploy/afterstage/minio-storage/backup.yaml", backup_text, f"key: {key}")
    if "type: Ingress" in minio_storage_text or "type: LoadBalancer" in minio_storage_text:
        fail(f"{MINIO_STORAGE}: MinIO must remain private behind the opt-in TLS tunnel")
    if "afterstage-minio:9001" in minio_tunnel_text:
        fail(f"{MINIO_TUNNEL}: the MinIO console must not be routed")

    print("OK: contrato de producción y overlay S3 opt-in validado")


if __name__ == "__main__":
    try:
        validate()
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
