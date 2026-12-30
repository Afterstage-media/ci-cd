# Private media scanner

The HTTP adapter streams request bytes into ClamAV `clamd` with INSTREAM, enforcing an exact `Content-Length`, a configurable maximum, an authentication token, SHA-256, and a bounded scanner timeout. It listens only on the Compose network (no host port). `/health` checks clamd PING; missing token prevents process startup. Any scanner or protocol failure returns 503 so the backend keeps the media quarantined.

Set the same strong `MEDIA_SCANNER_TOKEN` for the backend and scanner. Enable the optional `media-scanner` Compose profile only after the ClamAV service is healthy. `MEDIA_SCANNER_MAX_BYTES` must be at least the backend multipart maximum; `MEDIA_SCANNER_TIMEOUT_SECONDS` should align with `MEDIA_SCANNER_TIMEOUT_MS`. ClamAV signature updates and engine CPU/RAM are local infrastructure costs; there is no paid external service.
