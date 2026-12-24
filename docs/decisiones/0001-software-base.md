# 0001 — Software base por capa

- **Estado**: aceptada, con dos puntos abiertos (ver "Pendiente")
- **Fecha**: 2026-12-23
- **Evidencia**: [`../evaluacion-conexion.md`](../evaluacion-conexion.md) (bitácora de pruebas en mesa)
  y [`../investigacion/2026-12-conexion-mini-se.md`](../investigacion/2026-12-conexion-mini-se.md)

## Contexto

Hay que elegir con qué software se conecta el DJI Mini SE (original) a la ThinkPad a través
del Pixel 9a con Android 17, para observar en el sprint 1 y para control asistido en el
sprint 2. Las pruebas se hicieron en mesa, sin despegar, de noche y sin luz eléctrica.

## Decisión

| Capa | Elegido | Medido |
|---|---|---|
| Video en vivo (observar) | **DJI Fly → RTMP → MediaMTX** → RTSP / WebRTC | 1920×1080 H.264, ~30 fps, **≈0,45 s** de extremo a extremo (4 muestras: 0,42–0,50 s, reproducido por WebRTC en el navegador) |
| Telemetría para análisis | **FlightRecord de DJI Fly → Open DroneLog** | ~10 Hz, offline: posición, actitud, gimbal, batería, enlace y sticks |
| Telemetría en vivo y control (sprint 2) | **drone-bridge** (MSDK v4.18) | Compila sin cambios, arranca en Android 17, registra el SDK, ve el `DJI_MINI_SE`, telemetría a 2 Hz, RPC de lectura |
| Respaldo de video | scrcpy por `adb` en red | 19 fps a 1280×570; tumba los túneles de `adb` al arrancar |

Descartados o fuera por ahora:

- **RosettaDrone**: sin mantenimiento desde 2025-01 y con el video del Mini SE roto según su
  mantenedor. Queda como código de referencia.
- **QGroundControl**: no entra; la vía elegida no usa MAVLink.
- **WenuLink**: no se probó. Es la alternativa si drone-bridge se atasca.
- **ROS 2**: no hace falta todavía; `tools/rosbridge_probe.py` habla el mismo protocolo.

## Por qué

- La vía RTMP no necesita app propia, cumple de sobra el requisito de 1–3 s y entrega la
  resolución completa de la cámara.
- drone-bridge es el único candidato que se comprobó de punta a punta en este dron y este
  teléfono, y trae las protecciones que el control asistido necesita: modo de sticks apagado
  por defecto, corte a los 500 ms sin comandos y botón de pánico solo en el teléfono.
- Los logs de DJI Fly dan una telemetría más rica y frecuente que la de la app, sin riesgo.

## Consecuencias

- **El video de drone-bridge llega negro a la laptop en este teléfono**: entrega cuadros a
  28 fps pero totalmente negros, también con la cámara apuntando a una pantalla encendida. La app decodifica
  por hardware en el teléfono y el decodificador se reinicia en bucle; coincide con el fallo
  conocido de MSDK v4 en Pixel recientes.
- **La app sí decodifica, pero a ratos**: el piloto vio dos veces, en la pantalla de
  drone-bridge, la imagen que captaba la cámara del dron durante un instante. Encaja con el
  registro: el decodificador por hardware se recrea unas 25 veces por minuto, así que pinta
  algunos cuadros y vuelve a negro. La app reenvía lo que haya en su vista previa
  (`TextureView.getBitmap()` en `DroneVideoFeed.kt`), y en las dos mediciones desde la laptop
  (22 s y 30 s) solo llegó negro. El fallo es de estabilidad del decodificador, no de ausencia
  total de video.
- Mientras eso no se arregle, **video (DJI Fly) y control (drone-bridge) son excluyentes**: se
  usó una app u otra, nunca las dos, porque cada una toma el enlace USB con el mando. No se probó
  si pueden convivir.
- Por tanto la primera tarea del sprint 2 es darle video estable a drone-bridge. Primero,
  lo barato: averiguar por qué se reinicia el decodificador y probar la decodificación por
  software. Si no basta, reenviar el H.264 crudo que entrega el SDK y decodificarlo en la
  laptop, lo que evita el decodificador del teléfono.
- 0,45 s de retardo sirve para observar y para seguimiento lento; no sirve para un lazo de
  control rápido.
- Todo depende de MSDK v4, que DJI ya no mantiene. Una actualización de Android o del firmware
  puede romperlo: no actualizar el Pixel ni el dron a mitad de un experimento.
- La laptop tiene `ufw` activo: el teléfono llega a ella por `adb reverse`, no por la red.

## Pendiente

- Repetir la prueba de video de drone-bridge de día, mirando la vista previa de la app en el
  teléfono a la vez que lo que llega a la laptop, para saber si la app decodifica algo.
- Medir la latencia leyendo el RTSP con OpenCV, que es como lo consumirá el código.
- Probar el virtual stick: sin hélices primero, luego en campo abierto.
