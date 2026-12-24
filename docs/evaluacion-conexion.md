# Evaluación de vías de conexión — sprint 1

Objetivo: elegir, con mediciones propias, el software base por capa (video en vivo,
telemetría, control del sprint 2). Antecedentes y fuentes en
[`investigacion/2026-12-conexion-mini-se.md`](investigacion/2026-12-conexion-mini-se.md).

## Requisitos acordados

- Sprint 1: solo observar. El piloto vuela con el mando.
- Video en vivo en la ThinkPad con retardo aceptable de 1–3 s.
- Inferencia local en CPU / iGPU Intel; Colab para lo pesado y offline.
- Un solo teléfono: Pixel 9a con Android 17.
- Sprint 2: control asistido por virtual stick.

## Matriz

Estados: `pendiente`, `funciona`, `no funciona`. Toda celda medida lleva fecha en la bitácora.

| Vía | Estado | Latencia | Resolución / fps | Telemetría | Ruta a control | Esfuerzo | Mantenimiento | Licencia |
|---|---|---|---|---|---|---|---|---|
| T1 — scrcpy (espejo de DJI Fly) | pendiente | — | — | solo en pantalla | ninguna | mínimo | scrcpy activo | Apache-2.0 |
| T2 — DJI Fly RTMP → MediaMTX | pendiente | — | — | ninguna | ninguna | bajo | MediaMTX activo | MIT |
| T3 — FlightRecord → Open DroneLog | pendiente | offline | n/a | completa, offline | ninguna | bajo | activo | AGPL-3.0 |
| T4a — drone-bridge (MSDK v4) | pendiente | — | — | en vivo (ROS 2) | virtual stick | alto | 2 commits, 1 autor | MIT |
| T4b — WenuLink (MSDK v4) | pendiente | — | — | en vivo (MAVLink) | en desarrollo | alto | activo, 1 equipo | GPL-3.0 |
| Referencia — RosettaDrone | descartado como base | — | — | MAVLink | virtual stick | alto | parado desde 2025-01 | BSD-3 |

## Protocolo de pruebas en mesa

Condiciones comunes: dron sobre la mesa; **hélices retiradas** siempre que haya una app de
terceros conectada; laptop y teléfono en la misma red Wi-Fi. El USB-C del Pixel lo ocupa el
mando, así que `adb` va por depuración inalámbrica.

### T1 — scrcpy por Wi-Fi

1. En el Pixel: Opciones de desarrollador → Depuración inalámbrica → Vincular con código.
2. En la laptop: `adb pair <ip>:<puerto>` y luego `adb connect <ip>:<puerto>`.
3. Abrir DJI Fly con el dron enlazado y ejecutar `scrcpy --no-audio --max-fps 30`.
4. Anotar: ¿imagen o pantalla negra?, resolución, fps y latencia.

### T2 — RTMP hacia MediaMTX

1. En la laptop: `docker run --rm -it --network=host bluenviron/mediamtx:1.23.0`.
2. En DJI Fly: Transmisión → plataformas de streaming → RTMP, con
   `rtmp://<ip-laptop>:1935/dron`.
3. Leer el stream: `gst-launch-1.0 playbin uri=rtsp://localhost:8554/dron` o con OpenCV.
4. Anotar: ¿existe el menú con el Mini SE?, resolución, bitrate y latencia.

### T3 — telemetría offline

1. Copiar los logs: `adb pull /sdcard/Android/data/dji.go.v5/files/FlightRecord data/flightrecord/`.
2. Abrirlos con Open DroneLog (AppImage o Docker) y exportar CSV.
3. Anotar: versión del log, si descifra con la clave por defecto y qué campos trae.

Los logs contienen las coordenadas de despegue: se quedan en `data/`, que no se versiona.

### T4 — app MSDK v4 en el Pixel (compuerta)

Requiere una cuenta de desarrollador de DJI y una app key, que crea el dueño del dron.

1. Compilar `drone-bridge` en un contenedor Docker con el SDK de Android; si no abre en
   Android 17, bajar el `targetSdk` como hizo WenuLink; si aun así falla, probar WenuLink.
2. Comprobar, sin hélices y sin enviar comandos de vuelo: la app abre, registra el SDK, ve el
   dron, entrega telemetría y entrega video.
3. Anotar: qué hubo que cambiar para compilar y arrancar, latencia y estabilidad en 10 min.

### Cómo medir la latencia

La cámara del dron enfoca un reloj con milisegundos mostrado en la pantalla de la laptop. Con
el stream abierto al lado, una captura de pantalla muestra dos horas: la diferencia es el
retardo de extremo a extremo. Tres capturas por vía; se reporta la mediana.

## Criterios de decisión

1. Funciona con Mini SE + Pixel 9a / Android 17 (eliminatorio).
2. Latencia dentro de 1–3 s para observar; por debajo de 300 ms para cerrar un lazo de control.
3. Da telemetría en vivo y una ruta a virtual stick para el sprint 2.
4. Esfuerzo de puesta en marcha y de mantenimiento ante cambios de Android.
5. Proyecto mantenido, con licencia compatible con un repo público.

## Hipótesis a confirmar

- Video del día 1: RTMP → MediaMTX; scrcpy si el menú no existe en el Mini SE.
- Telemetría del sprint 1: FlightRecord → Open DroneLog.
- Base del sprint 2: `drone-bridge` o WenuLink según T4.
- QGroundControl entra solo si gana la vía MAVLink (WenuLink).

## Bitácora

| Fecha | Prueba | Resultado |
|---|---|---|
| 2026-12-23 | Investigación web | Matriz inicial e hipótesis; nada probado en hardware |
