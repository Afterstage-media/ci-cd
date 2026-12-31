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
3. Confirmar un proveedor privado de objetos y el gateway que lo integra. Para
   R2, verificar habilitación, bucket, Worker, bindings y lifecycle. Para MinIO,
   verificar una instancia dedicada a AfterStage, bucket y usuario propios,
   política privada, capacidad persistente y backups. El dominio `afterstage.ar`
   y una PVC `local-path` por sí solos no prueban ninguno de esos requisitos.
4. Después de agregar el secreto, configurar `MEDIA_SCANNER_URL` como
   `http://media-scanner:8080/scan`, inyectar el mismo secreto al backend y
   cambiar ambos Deployments a una réplica. Mantener las variables de carga
   del frontend en `false` hasta que exista soporte
   probado para el proveedor elegido.
5. Desde el host autorizado, comprobar `/health` del scanner y ejecutar con
   archivos sintéticos: limpio, EICAR/infectado y body interrumpido o timeout.
   Solo después de verificar resultado limpio, byte count, hash y fail-closed
   ante error se puede planear una activación aparte.

## Límites de escaneo y actualización privada

- El máximo app/scanner es `209715200` bytes (200 MiB). `clamd` se configura
  con `StreamMaxLength=209715200`, `MaxFileSize=209715200`,
  `MaxScanSize=419430400`, `MaxScanTime=600000` ms y `ReadTimeout=600` segundos.
  El timeout HTTP del scanner es 600 segundos y la concurrencia es 2. Si
  cualquiera de estos valores cambia,
  mantener el máximo de aplicación/scanner no mayor que ambos límites de stream
  y archivo de clamd.
- El contenedor oficial ejecuta Freshclam junto con clamd, con
  `FRESHCLAM_CHECKS=4` (cuatro consultas por día). Freshclam necesita salida
  HTTPS/DNS a los mirrors oficiales de ClamAV; no se publica ningún puerto de
  Freshclam o clamd fuera del Service `ClusterIP`.
- El scanner verifica `clamd VERSION` antes de `/health` y de cada `/scan`.
  Requiere una versión de firmas no nula y de hasta siete días. DB ausente,
  desconocida o más antigua devuelve 503; no se envía ningún objeto a estado
  limpio hasta que Freshclam actualice y el readiness vuelva a 200.
- El DB de firmas queda en el almacenamiento efímero del pod. Al reiniciar,
  Freshclam debe volver a cargar/actualizar el bundle; si no logra llegar a los
  mirrors, el scanner permanece no listo. Confirmar egress y revisar los logs
  de Freshclam junto con `/health` durante el rollout.

## Evidencia de aceptación sintética

- La integración de scanner del PR #262 se mergeó; CI de calidad y Conventional
  Commits pasaron. El build de imágenes `main-827` publicó el scanner digest
  fijado en este manifiesto y pasó el gate Grype.
- ClamAV 1.5.5 con DB 28210 detectó el objeto EICAR canónico exacto (68 bytes,
  SHA-256 `275a021bbfb6489e54d471899f7db9d1663fc695ec2fe2a2c4538aabf651fd0f`)
  y un ZIP válido que lo contiene; un PNG 1×1 sintético limpio obtuvo CLEAN.
  Infected y clean devuelven byte count y SHA-256 completos.
- El bundle observado estaba fechado el 13-12-2026 (~17.8 días); en el entorno
  aislado Freshclam no alcanzó `database.clamav.net`. El corte de siete días
  hizo que `/health` y `/scan` devolvieran 503. El CI verificó esa rama stale
  contra ClamAV real; el scan positivo usó un override de prueba de 30 días,
  que no se configura en producción.
- Un PNG válido con el texto EICAR solo en metadata `tEXt` se escaneó CLEAN.
  La fixture positiva de formato válido es ZIP. Esto no prueba detección en
  cada codificación multimedia; no declarar cobertura total de firmas en PNG o
  video a partir del EICAR.

## Estado observado al preparar el manifiesto

- Flux de AfterStage sigue el repositorio `ci-cd`, rama `main`, ruta
  `deploy/afterstage`; el overlay actual se aplica en producción `underkode`.
- Desde `fedemarkoo-Latitude-3420`, SSH no interactivo y con verificación de
  host conecta a `underkode`; se usó explícitamente
  `$HOME/.kube/afterstage.yaml`, contexto `k3d-afterstage`. No se usó ni se
  consultó el contexto `medio-under`.
- La observación del 30-12-2026 mostró backend 1/1, website 2/2 y nodo
  `k3d-afterstage-server-0`. El PVC `afterstage-media` está bound a
  `local-path`, solicita 20 GiB y su PV usa una ruta local del nodo. El host
  tenía 49 GiB libres en `/`; `kubectl top node` reportó 1.2 GiB usados y
  `free -h` 4.4 GiB disponibles. En `/app/uploads`, el mount del PVC reportó
  35,991,552 bytes usados y unos 50 GiB libres en el filesystem. Son medidas
  puntuales; el PVC no tiene cuota
  física separada y comparte el filesystem del host.
- No se identificaron CronJobs de backup en el clúster ni timers/servicios de
  backup en el host (solo apareció `dpkg-db-backup`). Esto no descarta un
  respaldo externo; el dueño de infraestructura debe confirmar cobertura y
  restauración antes de guardar allí objetos persistentes. El clúster no tiene
  overlay Flux de QA, así que producción no es un entorno aislado para pruebas.
- Flux está saludable: repo `ci-cd` en `main`, ruta `./deploy/afterstage`, y el
  repo separado `afterstage-secrets` en `./projects/afterstage/prod`. La
  kustomization de secretos declara descifrado SOPS con el Secret
  `afterstage-sops-age`, que existe en `flux-system`; no se leyó ni modificó su
  contenido. Este es el canal autorizado para agregar secretos cifrados en un
  cambio revisado de `afterstage-secrets`, no mediante valores en manifiestos o
  comandos de aplicación.
- En la cuenta Cloudflare Primary de AfterStage no aparece el Worker
  `afterstage-storage-gateway`; Cloudflare devuelve que R2 requiere habilitación
  desde Dashboard. No se creó ni cambió ningún recurso Cloudflare.
- No se encontró un overlay Flux QA. No se hizo rollout del scanner, no se creó
  un secreto productivo ni se probó almacenamiento sobre datos de producción.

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
- Una alternativa candidata sin nuevo proveedor sería MinIO privado dedicado a
  AfterStage en `underkode`, con bucket/usuario propios y acceso de mínimo
  privilegio. No se debe reutilizar la cuenta, bucket o credenciales de Orux.
  Aunque el host mostró 49 GiB libres y 4.4 GiB de memoria disponible, no se
  debe desplegar con el estado actual: no se confirmó respaldo/restauración de
  `local-path`, y no existe overlay aislado de QA. Antes de elegirlo hay que
  confirmar cuota para staging multipart y cuarentena, IOPS, backups, alertas,
  actualizaciones y operación después de reinicios.
- El adaptador debe emitir URLs temporales por parte ligadas a clave, tamaño y
  checksum; confirmar que la versión exacta de MinIO y el SDK firman
  `Content-Length`; validar owner/tenant en cada operación; completar y abortar
  desde el backend; y mantener el prefijo de cuarentena inaccesible hasta
  respuesta `CLEAN`. El endpoint de carga puede aceptar URLs firmadas; la
  consola de MinIO y el bucket no deben quedar públicos. Se necesitan pruebas
  sintéticas de limpio, EICAR, tamaño falso, cruce de tenant, interrupción,
  reanudación, expiración y abort antes de encender la feature.

No se habilitó R2 ni una suscripción. El acceso a `underkode` ya quedó
verificado, pero MinIO sigue siendo una opción condicional, no un proveedor
confirmado. El próximo paso operativo es confirmar backups/restauración y crear
un overlay QA aislado o un harness temporal fuera de producción; luego hacer
una prueba sintética de MinIO + scanner antes de proponer cualquier activación.
