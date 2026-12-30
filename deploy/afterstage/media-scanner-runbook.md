# Scanner de medios privado

Este manifiesto está incluido en el overlay Flux de AfterStage producción, pero
los Deployments `clamav` y `media-scanner` quedan en `replicas: 0`. El Service
es `ClusterIP`; no hay Ingress, Route ni puerto público. La aplicación mantiene
`MEDIA_SCANNER_URL` vacío, así que ninguna carga se envía a este scanner.

## Requisitos antes de activarlo

1. En el host autorizado `underkode`, confirmar el kubeconfig de AfterStage y
   capacidad para los requests/limits declarados. No aplicar estos recursos en
   el clúster nativo de Orux ni en `medio-under`.
2. En el repositorio privado `Afterstage-media/afterstage-secrets`, agregar
   `MEDIA_SCANNER_TOKEN` a `projects/afterstage/prod/afterstage-secrets.sops.yaml`
   usando SOPS + age. Generar un token aleatorio de al menos 32 bytes y distinto
   de `MEDIA_GATEWAY_SERVICE_TOKEN`. No copiarlo al repositorio de aplicación,
   GitHub Actions logs, esta documentación ni el chat.
3. Confirmar en el entorno Cloudflare de AfterStage que R2 está habilitado, que
   existe el bucket `afterstage-media`, que el Worker gateway y sus bindings
   están desplegados, y que lifecycle elimina multipart incompletos y objetos
   de cuarentena vencidos. El dominio `afterstage.ar` por sí solo no prueba
   ninguno de esos requisitos.
4. Después de agregar el secreto, configurar `MEDIA_SCANNER_URL` como
   `http://media-scanner:8080/scan`, inyectar el mismo secreto al backend y
   cambiar ambos Deployments a una réplica. Mantener las variables de frontend
   `VITE_R2_MEDIA_UPLOADS` y `VITE_R2_MULTIPART_UPLOADS` en `false`.
5. Desde el host autorizado, comprobar `/health` del scanner y ejecutar con
   archivos sintéticos: limpio, EICAR/infectado y body interrumpido o timeout.
   Solo después de verificar resultado limpio, byte count, hash y fail-closed
   ante error se puede planear una activación aparte.

## Estado observado al preparar el manifiesto

- Flux de AfterStage sigue el repositorio `ci-cd`, rama `main`, ruta
  `deploy/afterstage`; el overlay actual se aplica en producción `underkode`.
- Este entorno no tiene kubeconfig ni `kubectl`, y no cuenta con SSH config ni
  agente SSH. El contexto Latitude `medio-under` no pertenece a AfterStage y no
  debe usarse para el rollout.
- En la cuenta Cloudflare Primary de AfterStage no aparece el Worker
  `afterstage-storage-gateway`; Cloudflare devuelve que R2 requiere habilitación
  desde Dashboard. No se creó ni cambió ningún recurso Cloudflare.
- No se encontró un overlay Flux QA. Por eso no se hizo rollout del scanner ni
  se creó un secreto productivo.

## Alternativas sin habilitar R2

- La búsqueda en los repositorios y manifiestos de AfterStage no encontró
  MinIO ni un endpoint S3-compatible ya configurado. La PVC `afterstage-media`
  solicita 20 GiB con `local-path`, pero ese request no demuestra capacidad
  libre, rendimiento, backup ni una ruta directa de upload. El fallback local
  del backend seguiría pasando los bytes por la aplicación.
- El código del adaptador prefirmado de Orux Business no está disponible en los
  repositorios de AfterStage revisados. El conector Business disponible ofrece
  carga de archivos en Base64; no revela configuración de storage ni una ruta
  de presign. No se consultaron archivos, buckets, secretos ni datos de Orux.
- Una alternativa candidata, si el host ya tiene disco y recursos suficientes,
  sería MinIO privado dedicado a AfterStage en `underkode`, con bucket/usuario
  propios y acceso de mínimo privilegio. No se debe reutilizar la cuenta,
  bucket o credenciales de Orux. Antes de escogerla hay que verificar capacidad
  libre para cuota, staging multipart y cuarentena, IOPS, backups, alertas,
  actualizaciones y operación después de reinicios.
- El adaptador debe emitir URLs temporales por parte ligadas a clave, tamaño y
  checksum; confirmar que la versión exacta de MinIO y el SDK firman
  `Content-Length`; validar owner/tenant en cada operación; completar y abortar
  desde el backend; y mantener el prefijo de cuarentena inaccesible hasta
  respuesta `CLEAN`. El endpoint de carga puede aceptar URLs firmadas; la
  consola de MinIO y el bucket no deben quedar públicos. Se necesitan pruebas
  sintéticas de limpio, EICAR, tamaño falso, cruce de tenant, interrupción,
  reanudación, expiración y abort antes de encender la feature.

No se habilitó R2 ni una suscripción. Esta evaluación deja MinIO como opción
condicional, no como proveedor confirmado: el host autorizado y la capacidad
no se pueden consultar desde el entorno actual.
