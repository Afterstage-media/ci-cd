# afterstage — CI/CD

Repositorio de automatización, imágenes, despliegue y operación.

Incluye GitHub Actions, Docker, k3s, Flux, Cloudflare Tunnel y scripts de
versionado. El código de aplicación vive en:

- [frontend](https://github.com/afterstage/frontend)
- [backend](https://github.com/afterstage/backend)

## Escáner privado de medios

No se encontró un scanner/clamd configurado en el checkout. Se agregó una opción self-hosted de ClamAV al perfil opcional `media-scanner`: el adaptador HTTP solo vive en la red interna de Compose, no publica puertos, valida bearer, tamaño y timeout, y transmite el body a `clamd` con INSTREAM. ClamAV solo se promociona después de responder limpio; errores permanecen en cuarentena.

El perfil no se activa por defecto y el backend queda con token vacío, así que no puede promover. Para probarlo en un entorno privado, definir un `MEDIA_SCANNER_TOKEN` fuerte, `MEDIA_SCANNER_URL=http://media-scanner:8080/scan`, habilitar `VITE_R2_MULTIPART_UPLOADS=true` solo después de validar scanner/gateway, y usar `docker compose --profile media-scanner up --build`. ClamAV necesita descargar firmas y reservar aproximadamente 2 GiB RAM; no implica proveedor pago, pero sí recursos locales.
