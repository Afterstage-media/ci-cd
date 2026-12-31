# afterstage en `underkode`

Este overlay está destinado exclusivamente al cluster k3d `afterstage` de la
miniPC `underkode`. No debe aplicarse con el contexto del cluster nativo de
Orux.

## Secretos de producción

Los valores reales viven en el repositorio privado
`Afterstage-media/afterstage-secrets`, cifrados con SOPS + age y con umbral de
dos identidades. En `underkode` deben existir, con permisos `0600`:

- `/home/fedemarkoo/.config/afterstage/github-read-token`: token de lectura
  para `Afterstage-media/afterstage-secrets`.
- `/home/fedemarkoo/.config/age/afterstage-prod-keys.txt`: las dos identidades
  age requeridas para descifrar producción.

Flux sincroniza ese repositorio, descifra durante la reconciliación y aplica
sólo `afterstage-secrets` y `afterstage-cloudflared` al namespace `afterstage`.
No se guardan valores descifrados en el checkout de la aplicación ni en Git.

## Preflight

Desde `underkode`:

```bash
export KUBECONFIG="$HOME/.kube/afterstage.yaml"
kubectl get nodes
kubectl get namespace afterstage
./scripts/bootstrap-afterstage-flux.sh
```

Los dos Secrets son obligatorios y se sincronizan desde el repositorio privado.
`MONGODB_URI`, `JWT_SECRET` e `INBOUND_EMAIL_WEBHOOK_SECRET` no deben
sustituirse por valores de ejemplo. Para habilitar respuestas desde `/admin/correo`
también deben cargarse `SMTP_HOST`, `SMTP_USER`, `SMTP_PASS` y `SMTP_FROM` en
`afterstage-secrets`. El agente genera el contenido y `crear_nota_con_ia` sólo
guarda el borrador en Afterstage, por lo que no requiere una `AI_API_KEY`. Esa
clave sólo es opcional si se habilitan herramientas internas de regeneración editorial.
El módulo de novedades usa `GEMINI_API_KEY`, que debe agregarse al repositorio
privado `Afterstage-media/afterstage-secrets` para habilitar análisis y copy con
Gemini. Sin la clave, el scrapeo y la consulta de resultados siguen disponibles,
pero la generación informa que falta la configuración.

Los dos valores editoriales de prensa son opcionales. El backend guarda el enlace
al kit de CZ sin credenciales. Para buscar originales dentro de la carpeta, usar
`EDITORIAL_PRESS_DRIVE_API_KEY` limitada a Google Drive API. Para descargar y
componer un visual con marca, sumar `EDITORIAL_PRESS_IMAGE_POLICIES_JSON` con
evidencia de permiso de uso y adaptación. Ambos se sincronizan cifrados en
`afterstage-secrets`. No usar una clave de Gemini ni políticas de ejemplo.

El token del túnel vive únicamente en `afterstage-cloudflared`. La conexión a
MongoDB usa `MONGODB_URI` contra Atlas/cloud; no se despliega MongoDB local ni
se monta un certificado X.509 en el backend. No aplicar los archivos
`*.example.yaml`: sólo documentan el contrato de claves.

## Aplicar

Con el repositorio `ci-cd` disponible en `underkode`:

```bash
export KUBECONFIG="$HOME/.kube/afterstage.yaml"
./scripts/deploy-afterstage.sh
```

El túnel nombrado debe tener la ruta `afterstage.ar -> http://website:80` en
Cloudflare. La configuración del túnel no se guarda en Git; el token continúa
en el Secret `afterstage-cloudflared`.

Las cargas multipart siguen apagadas y la aplicación conserva el flujo local
legado. R2 no está habilitado. Hay un overlay S3/MinIO opt-in en
`deploy/afterstage/minio-storage`; no está incluido en este Kustomization,
requiere scanner, backup/restore verificado, endpoint TLS para presign y
validación aislada antes de conectar backend o frontend.

## Etapas de autenticación opcionales

El rollout normal mantiene `JWT_KEY_ROTATION_ENABLED=false` y
`AUTH_CAPTCHA_ENABLED=false`. La aplicación sigue usando los defaults actuales
de HS256, `iss=afterstage` y `aud=afterstage-web`; ningún secreto nuevo es
necesario para desplegar este código.

### Rotación JWT

La rotación está separada de los access/refresh tokens de MCP. MCP emite tokens
opacos aleatorios y guarda sus hashes; `JWT_SIGNING_KEY` sólo firma los JWT de
sesión web, incluso la cookie de sesión que usa la pantalla de autorización
OAuth. No reemplaces `JWT_SECRET`: también sostiene verificaciones de tokens
legacy y HMAC de idempotencia/rate limit.

Para activar una rotación posterior:

1. Generá una clave aleatoria de al menos 32 bytes exclusiva para JWT web. No la
   reutilices como secreto de OAuth ni como `JWT_SECRET`.
2. Provisioná `JWT_SIGNING_KEY` en el repositorio privado de secretos mediante
   el flujo SOPS/age ya usado por `afterstage-secrets`. Nunca la pongas en este
   repo, en ConfigMap, logs o argumentos de shell.
3. Elegí un `JWT_SIGNING_KID` único. Programá `JWT_KEY_ROTATION_ACTIVATED_AT`
   en UTC y `JWT_LEGACY_VERIFY_UNTIL` como máximo 15 minutos después; activá
   `JWT_KEY_ROTATION_ENABLED=true` sólo cuando la clave y esos valores estén
   presentes. La aplicación rechazará una configuración incompleta.
4. Verificá login, refresh de una sesión existente, aceptación temporal de un
   token sin `kid` firmado con el `JWT_SECRET` previo, y rechazo de `kid`
   desconocido, algoritmo distinto, issuer/audience incorrectos y legacy
   vencido. El verificador no prueba claves alternativas ante un `kid` inválido.
5. Conservá el `JWT_SECRET` previo durante la ventana legacy. Tras la ventana,
   el refresh opaco de las sesiones con registro en DB continúa emitiendo JWT
   con el `kid` activo; las sesiones legacy sin refresh pueden pedir login de
   nuevo si no se migraron durante la ventana.

No se activó esta etapa. En esta tarea no se verificó si ya hay una clave nueva
en el almacén privado ni se acordó una ventana de corte. La rotación no se debe
habilitar en el mismo rollout que el código base.

### CAPTCHA adaptativo de login

La app implementa Turnstile opcional, cargado sólo después de superar el umbral
configurado de solicitudes de login. El umbral cuenta intentos por IP y por
identificador, compartidos entre `/api/auth/login` y `/oauth/login`; no es un
desafío permanente. La API valida el token en servidor contra Turnstile y
comprueba hostname y acción `login`. Sin integración completa, el flag debe
seguir apagado.

Para activarlo después:

1. Crear un widget Turnstile permitido para `afterstage.ar` y confirmar que el
   backend puede llegar a `challenges.cloudflare.com`.
2. Guardar su secreto como `TURNSTILE_SECRET_KEY` en `afterstage-secrets` vía
   SOPS/age. El site key público va en `TURNSTILE_SITE_KEY` del ConfigMap.
3. Mantener `AUTH_CAPTCHA_ENABLED=false` mientras se provisionan ambas piezas.
   Luego se puede activar `AUTH_CAPTCHA_ENABLED=true` y configurar
   `AUTH_CAPTCHA_AFTER_ATTEMPTS` entre 3 y 10 (default 5) en un cambio GitOps.
4. Validar con tokens sintéticos/mock que hostname/acción incorrectos, token
   vencido y falla del proveedor no autentiquen; probar la UI web y el login
   del consentimiento OAuth.

El flag está apagado y no hay site key/secret de Turnstile verificados en este
flujo. No se contrató ni se configuró un servicio. Si Turnstile no está
provisionado, la política permanece en rate limiting distribuido; CAPTCHA no
bloquea ni cambia la experiencia de login mientras el flag siga apagado.

## Verificación

```bash
curl --fail --silent --show-error https://afterstage.ar/health
curl --fail --silent --show-error https://afterstage.ar/monetizar
kubectl -n afterstage logs deployment/cloudflared --tail=100
```

Si el endpoint público devuelve 502, revisar primero `endpoints` y luego los
logs de `cloudflared`; un Service sin endpoints vuelve a producir el mismo
error aunque el túnel esté conectado.
