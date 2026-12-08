# Cinco veces equivocados: lo que aprendimos al medir de verdad un sistema de agentes

*Gabriel Valverde · Universidad Villanueva*

En la primera parte conté cómo montamos una plataforma para orquestar agentes
con Claude y cómo la probamos con tickets de atención al cliente de un seguro.
Esta segunda parte va de otra cosa: de cuántas veces nos equivocamos al sacar
conclusiones y de qué cambió cuando dejamos de fiarnos de nosotros mismos.

Todo el código, los datos y los errores están en abierto: https://github.com/gvalverd/plataforma-agentica.

## La hipótesis de partida

La idea era la de casi todo el mundo: **a cada tarea, su modelo**. Un modelo
pequeño y barato (Haiku) para lo fácil, uno grande (Opus) para lo difícil y un
reparto en medio. Más agentes, más especialización, mejor resultado.

Hicimos cuatro rondas de pruebas. En cada una creímos tener la respuesta y en cada una
algo la desmontó.

## Ronda 1: el equipo de especialistas perdió contra un agente solo

Montamos un equipo: triaje, especialistas, redactor y revisor. Lo comparamos con
un único agente que lo hacía todo. **El agente único ganó en calidad y costó
menos.** Cada traspaso entre agentes perdía contexto, y el revisor con Opus
encarecía cada ticket sin arreglar lo que importaba.

Primer error: suponer que dividir el trabajo como lo dividiría una empresa
mejora el resultado. Con modelos de lenguaje, cada traspaso es un sitio más
donde perder información.

## Ronda 2: el agente barato hizo un reembolso que nadie pidió

Probamos siete arquitecturas con el mismo conocimiento compartido. La más
barata ordenó un reembolso que el cliente no había pedido. Y el juez automático
que usábamos para puntuar tenía mal una de las respuestas de referencia: durante
un rato premiamos la respuesta equivocada.

Segundo error: medir con un juez que nadie había revisado.

## Ronda 3: el control va en la plataforma, no en el modelo

Añadimos **precondiciones** en el motor. Antes de ejecutar una acción con
efectos (un reembolso, abrir un siniestro), la plataforma comprueba que se dan
las condiciones: que el cliente lo pida y que antes se hayan consultado los
recibos. Si no se cumplen, la acción no se ejecuta, la pida quien la pida.

La sorpresa fue **quién intentó saltárselas: Opus.** El modelo más capaz
revisaba los recibos por iniciativa propia, veía un cobro doble y quería
devolverlo, aunque el cliente solo preguntaba si su póliza seguía vigente. El
modelo potente no es el más prudente: es el que más hace.

Aquí cometimos el tercer error. Lanzamos 24 tickets a la vez y Opus terminó el
primero, así que escribimos que «no se puede paralelizar» era falso. Pero lanzar
24 copias del mismo agente **ya es un sistema multiagente, solo que sin
coordinación**, y solo funciona si los tickets no tienen nada en común.

## Ronda 4: cuando los tickets sí comparten algo

Lo comprobamos: un mismo cliente escribe a la vez por la web, por email y por
teléfono por el mismo cobro doble. Las copias independientes ordenaron **tres
reembolsos** del mismo recibo y abrieron dos expedientes del mismo siniestro. La
supervisora los aprobó todos porque, uno a uno, eran correctos.

Lo arreglamos sin añadir otro modelo: un **registro de efectos** en la
plataforma que recuerda qué se ha hecho con cada póliza e importe. Coste extra:
cero.

También medimos qué pasa si Opus lo atiende todo con una cuota de tokens: los
casos difíciles esperaron **cuatro veces más**, porque el 81 % de la cuota de
Opus se iba en tickets triviales.

## El problema de fondo: nos estábamos midiendo a nosotros mismos

Cuatro rondas, cuatro conclusiones y una sospecha incómoda. Los 12 tickets con los
que medíamos eran los mismos con los que habíamos ajustado el triaje y las
precondiciones. Es como corregir un examen que has escrito tú, sabiendo las
respuestas.

Así que lo repetimos en serio, con tres reglas:

1. **Registrar el protocolo antes de gastar un euro.** Hipótesis, métricas y
   criterio de éxito, guardados en git antes de ejecutar. Cualquier cambio
   posterior queda anotado con su fecha y su motivo.
2. **Un corpus nuevo que nadie hubiera visto:** 120 tickets de 19 tipos sobre una
   cartera sintética de 30 pólizas. La respuesta correcta sale de reglas, no de
   un modelo. Un modelo que no participa en la prueba redacta los textos. Un
   tercio sirve para ajustar y dos tercios para medir, sin tocarlos.
3. **Un tope de gasto que hace cumplir el código:** 10 dólares para todo el
   estudio. Si una fase se queda sin saldo, no arranca.

## Lo que salió

**El router aguanta.** Con un triaje con criterios explícitos (Haiku por
defecto, Opus para reclamaciones y casos confusos) acertó exactamente los mismos
tickets que Opus para todo: 93,7 % frente a 93,7 %. Costó el **31 %** y solo
usó Opus en uno de cada cuatro tickets.

**Opus vuelve a actuar por su cuenta.** Sin precondiciones, ordenó reembolsos no
pedidos en 2 de 20 tickets nuevos; con ellas, en ninguno. Es la dirección
esperada, pero con esta muestra no es estadísticamente significativo (p = 0,5).
Diez dólares dan para lo que dan, y preferimos decirlo.

Y dos cosas que no buscábamos y que son, probablemente, lo más útil del estudio:

**Nuestro control estaba sobreajustado.** La precondición del reembolso
comprobaba que el ticket hablara de devoluciones con una lista de palabras:
`devol`, `reembols`, `cobr`… La habíamos escrito mirando tickets que decían
«devolváis». Los clientes nuevos escribieron «que me **devuelvan**», que no
contiene «devol». Resultado: en las reclamaciones con un cobro doble real, todas
las configuraciones quisieron hacer lo correcto y el motor se lo impidió. Y al
revés: «me he **carg**ado el paragolpes» contiene «carg», así que la precondición dejó pasar un
reembolso de 90 € en un siniestro de coche.

Un control en la plataforma es tan bueno como su condición. Una lista de
palabras clave es otro modelo, peor que el de lenguaje y sin probar fuera de
muestra. Sin un corpus nuevo, no lo habríamos visto nunca.

**El que se satura es el modelo barato.** Databricks limitó las peticiones a
Haiku según el nivel de tarifa del espacio de trabajo: 340 reintentos y
69 ejecuciones fallidas. Opus no tuvo ninguno. Llevábamos dos rondas
preocupados por la cuota de Opus y el cuello de botella real estaba en el otro
extremo. Solo lo vimos porque antes de esta fase hicimos que la plataforma, y no
la librería, gestionara y registrara cada reintento.

## Lo que me llevo

- **Más agentes no es mejor.** Un agente bien instruido gana a un equipo que se
  pasa el trabajo de mano en mano.
- **El modelo potente no es el prudente.** Las acciones con consecuencias se
  controlan en la plataforma, antes de ejecutarlas, no confiando en el modelo.
- **Pero el control también hay que probarlo fuera de muestra.** Una regla
  escrita mirando los casos que ya conoces falla con los que no conoces.
- **Un router con criterios explícitos da la calidad del modelo grande a un tercio de su coste.**
- **Paralelizar sin coordinar solo vale si las tareas no comparten nada.** Cuando
  comparten algo con una clave clara, basta un registro en la plataforma; no hace
  falta otro agente.
- **Registra el protocolo antes de medir y mide con casos nuevos.** Los dos
  hallazgos más útiles (el control sobreajustado y el límite del modelo barato)
  solo aparecieron con tickets que nadie había visto.

Queda una fase del estudio (carga y coordinación con el corpus nuevo) y validar
el juez automático con etiquetas humanas. Lo contaré en la tercera parte, con
los errores que salgan.

*El estudio completo costó menos de 10 dólares en llamadas a modelos. El
protocolo, el corpus, los resultados en bruto y la lista de errores están en
el repositorio.*
