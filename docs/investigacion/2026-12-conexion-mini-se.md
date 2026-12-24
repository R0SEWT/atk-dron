# Conexión del DJI Mini SE con Linux — investigación (2026-12-23)

Investigación solo en web: no se instaló ni probó nada en hardware. Hecha con IA generativa
(Claude) y pendiente de validar en mesa.

**Etiquetas.** *Verificado* = leído en la fuente primaria enlazada. *Sin verificar* = dato de
segunda mano o inferido; se trata como hipótesis hasta probarlo.

## A. Soporte del SDK de DJI

| Dato | Estado | Fuente |
|---|---|---|
| El soporte del Mini SE entró en MSDK v4 Android **4.16** (artefacto del 2021-12-29) | Verificado | [Maven Central](https://repo1.maven.org/maven2/com/dji/dji-sdk/) |
| 4.16 expone cámara, controlador de vuelo, gimbal y mando para Mini 2, Mini SE y Air 2S | Sin verificar (resumen de prensa) | [DroneDJ, 2022-01-03](https://dronedj.com/2022/01/03/dji-sdk-mini-2-se-air-2s/) |
| Última versión de v4: **4.18** (2024-10-24) | Verificado | Maven Central |
| El Mini SE aparece nombrado en la referencia de la API v4 | Verificado | [FlightController](https://developer.dji.com/api-reference/android-api/Components/FlightController/DJIFlightController.html) |
| Virtual stick: API genérica, comandos a 5–25 Hz, sin exclusión del Mini SE | Verificado para la API | misma referencia |
| El Mini 2 no soporta misiones de waypoints; solo virtual stick | Verificado (Mini 2). Para Mini SE: sin verificar | [dji-sdk issue 1282, 2024-04-07](https://www.github.com/dji-sdk/Mobile-SDK-Android/issues/1282) |
| **MSDK v5 no soporta el Mini SE** (lista de v5.21.0, 2026-12-01) | Verificado | [Tutorial MSDK v5](https://developer.dji.com/doc/mobile-sdk-tutorial/en/) |
| v4 ya no recibe actualizaciones | Verificado | [issue 1343, 2025-08-27](https://github.com/dji-sdk/Mobile-SDK-Android/issues/1343) |
| v4 **no se adaptará a Android 15 ni a páginas de 16 KB** | Verificado | [issue 1352, 2026-02-11](https://github.com/dji-sdk/Mobile-SDK-Android/issues/1352) |
| v4 sin mantenimiento ni personal de soporte; `LiveStreamManager` (RTMP desde el SDK) falla en Pixel 8a / Android 16 | Verificado | [issue 1355, 2026-08-12](https://github.com/dji-sdk/Mobile-SDK-Android/issues/1355) |
| El decodificado por hardware del video del Mavic Mini / Mini SE da problemas; se recomienda software | Sin verificar (artículo tras login) | [Foro del SDK](https://sdk-forum.dji.net/hc/en-us/articles/4674075760153) |
| Todavía se emiten app keys nuevas para v4 | Sin verificar (proyectos de ago–oct 2026 las usan) | — |

## B. RosettaDrone y sucesores

**RosettaDrone** — <https://github.com/RosettaDrone/rosettadrone>

- Último commit: 2025-01-09. Sin releases ni APK precompilado. BSD-3. *Verificado.*
- Hay que compilarlo con app key propia de DJI y una clave de Google Maps. *Verificado.*
- `dji-sdk:4.16.4`, `targetSdk` 33, `minSdk` 24. *Verificado.*
- Salidas: MAVLink hacia QGroundControl/MAVSDK; H.264 por RTP/UDP al puerto 5600 de QGC. El
  reenvío RTP a una IP arbitraria es "solo Mavic Pro 2". Sin RTSP. *Verificado.*
- **Video en el Mini SE**: el mantenedor reporta que nunca le funcionó (2023-03-31) y que
  seguía roto al reprobar (2024-04-10). *Verificado* —
  [issue 131](https://github.com/RosettaDrone/rosettadrone/issues/131),
  [issue 122](https://github.com/RosettaDrone/rosettadrone/issues/122).
- Un usuario (Mini SE, OnePlus 9R, 2023-08) sí vio video en QGC 4.2.8 sobre Ubuntu 20, pero
  con GStreamer directo iba muy retrasado. *Verificado* —
  [issue 174](https://github.com/RosettaDrone/rosettadrone/issues/174).
- No se encontraron reportes en Android 15–17 ni en Pixel 8/9.

**WenuLink** — <https://github.com/WenuLink/wenu-link-android>

- Anunciado por un colaborador de RosettaDrone el 2026-01-15. Kotlin, MAVLink + WebRTC,
  GPL-3.0, último push 2026-10-20. *Verificado.*
- Telemetría, MAVLink y WebRTC "completos"; control de vuelo y misiones "en desarrollo".
- Mini SE: "pendiente de prueba" (wiki, 2026-09-17). *Verificado.*
- **Mismo teléfono que el nuestro**: en un Pixel 9a con Android 17 la app no abría
  (2026-08-20); funcionó al bajar el `targetSdk` por debajo del requisito de 16 KB
  (2026-09-15). *Verificado* —
  [issue 120](https://github.com/WenuLink/wenu-link-android/issues/120).

**drone-bridge** — <https://github.com/jeanpedrogl/drone-bridge>

- "Probado solo en un DJI Mini SE". MIT. Creado el 2026-10-02, 2 commits. *Verificado.*
- Telemetría y video hacia ROS 2 Humble por rosbridge WebSocket (puerto 9090).
- Video recodificado a JPEG "con retardo y menor calidad".
- Modo de velocidad con dead-man de 500 ms; despegue, aterrizaje y RTH.
- `targetSdk` 37; no indica teléfono ni versión de Android probados.

**Otros**

- [Drone-AI-Vision-Control](https://github.com/pazdzioch87/Drone-AI-Vision-Control): Mini 2,
  MSDK 4.16.4, RTMP a nginx, AGPL-3.0. *Verificado.*
- Riesgo en teléfonos recientes: Mavic Air 2 + Pixel 7 Pro + Android 16 con la app de ejemplo
  de 4.18 da video negro o con 1–2 min de retardo, y DJI no prevé arreglo. *Verificado* —
  [issue 1347, 2025-10-20](https://github.com/dji-sdk/Mobile-SDK-Android/issues/1347).

## C. Video en vivo sin app propia

1. **DJI Fly → RTMP → MediaMTX.** DJI Fly 1.4.12 (2021-10-10) añadió livestream RTMP
   (720p/1080p, 3 o 5 Mbps) — *verificado* en
   [DroneDJ](https://dronedj.com/2021/10/10/dji-fly-app-update-android-12-livestream/).
   Que el **Mini SE** muestre ese menú: *sin verificar*. Retardo típico de segundos. Solo
   video. MediaMTX v1.23.0 salió el 2026-12-21.
2. **Espejo de pantalla con scrcpy.** Sin evidencia de si DJI Fly bloquea la captura
   (`FLAG_SECURE`) ni cifras de latencia: *sin verificar*.
3. **Apps cerradas.** [Litchi](https://flylitchi.com/drones) lista el Mini SE (*verificado*);
   sus waypoints en este modelo irían por virtual stick (*sin verificar*).
   [Dronelink](https://www.dronelink.com/supported-drones) lo soporta con APK fuera de Play
   Store (*verificado*). Ninguna expone una API para código propio.
4. **Ingeniería inversa, sin SDK.** [DJI-Link](https://github.com/Kolya080808/DJI-Link) hace
   que una Raspberry Pi Zero 2 W se presente al mando como si fuera el teléfono; solo cubre el
   Mavic Mini 1. [arXiv 2309.05913](https://arxiv.org/abs/2309.05913) analiza los comandos del
   enlace Wi-Fi del Mini SE como investigación de seguridad, no como cliente de video.

## D. Telemetría offline

- DJI Fly escribe logs `FlightRecord` `.txt`.
  [dji-log-parser](https://github.com/lvauvillier/dji-log-parser) lee las versiones 1–14; las
  13+ necesitan una clave de DJI para descifrarse. *Verificado.*
- [Open DroneLog](https://github.com/arpanghosh8453/open-dronelog) v4.0.0 (2026-12-07),
  AGPL-3.0: AppImage, `.deb` y Docker; trae una clave DJI compartida por defecto; necesita
  conexión la primera vez que importa un log v13+; exporta CSV, JSON, GPX y KML. *Verificado.*
  Lee los logs del Mini SE (versión 14): *verificado en mesa (2026-12-23)*.
- Ruta en Android: `Android/data/dji.go.v5/files/FlightRecord`; se saca con `adb pull`.
  *Verificado en mesa (2026-12-23, Android 17).*
- El Mini SE tendría subtítulos de video con telemetría embebida en el MP4. *Sin verificar.*

## E. Reconstrucción 3D y SLAM

Los cuatro proyectos de la lista inicial existen:

| Proyecto | Qué es | Estado |
|---|---|---|
| [Drone-TM](https://github.com/hotosm/drone-tm) | Gestor de tareas de mapeo (HOT + NAXA) con procesado ODM | Release 2026.16.7; lista el Mini SE "solo vía Litchi" |
| [ABot-Recon](https://github.com/amap-cvlab/ABot-Recon) | Reconstrucción 3D en streaming desde video (poses + nube de puntos) | arXiv 2608.27529; código y pesos publicados; validado en A100 |
| [StreamSplat](https://github.com/DSL-Lab/StreamSplat) | Gaussian Splatting dinámico online, feed-forward | ICLR 2026; sin archivo de licencia |
| [Stable3R](https://github.com/venite-xjc/Stable3R) | Reconstrucción 3D en streaming | NeurIPS 2026; repo del 2026-11-26; licencia poco clara |

Opciones mantenidas para reconstrucción desde video monocular:

- **COLMAP 4.2.1** (2026-09-29): SfM de referencia; el mapper global ya viene integrado y
  GLOMAP quedó archivado.
- **gsplat** (Apache-2.0, activo): entrenador de 3DGS; funciona en una T4 de Colab.
  `nerfstudio` está parado desde 2025-07-29.
- **OpenDroneMap 3.6.2**: fotogrametría madura para ortofotos y mallas; funciona en CPU.
- **Feed-forward**: VGGT, π³, MapAnything, Depth Anything 3 — nivel investigación.

SLAM visual monocular: MASt3R-SLAM, VGGT-SLAM, DPVO / DPV-SLAM, DROID-SLAM, pySLAM (el más
cómodo para experimentar) y ORB-SLAM3 como línea base clásica sin mantenimiento.

## Riesgos principales

- MSDK v4 está abandonado: puede romperse con una actualización de Android o del firmware.
- El video del Mini SE a través del SDK es un punto débil conocido.
- La latencia de RTMP descarta el control en lazo cerrado; el virtual stick exige 5–25 Hz y
  el Mini SE no detecta obstáculos.
- DJI Fly y una app MSDK probablemente no pueden usar el USB del mando a la vez
  (*sin verificar*).
- Los repos más relevantes son de un solo autor y tienen semanas de vida.

## Lo que no se pudo verificar

- Las notas de versión de MSDK v4 en la web de DJI y un anuncio formal de fin de vida.
- La latencia de scrcpy.
- El comportamiento de los subtítulos de video.

Resuelto después en mesa (ver la bitácora de
[`../evaluacion-conexion.md`](../evaluacion-conexion.md)): el Pixel 9a con Android 17 usa
páginas de 4 KB, la ruta de `FlightRecord` es la esperada y DJI sigue emitiendo app keys
nuevas para MSDK v4, DJI Fly sí ofrece RTMP con el Mini SE y no bloquea la captura de pantalla.
