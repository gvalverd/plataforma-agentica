Nos equivocamos cinco veces midiendo un sistema de agentes con Claude. Esto es lo que aprendimos.

Probamos agentes para atención al cliente de un seguro: triaje, siniestros, reembolsos. En cada ronda creímos tener la respuesta, y en cada ronda algo la desmontó:

1️⃣ Un equipo de agentes especialistas perdió contra un único agente bien instruido. Cada traspaso pierde contexto.

2️⃣ El modelo más potente (Opus) fue el que intentó hacer reembolsos que nadie pidió. El potente no es el prudente.

3️⃣ Lanzar 24 copias de un agente a la vez ya es un sistema multiagente sin coordinación. Cuando un cliente escribió por tres canales, salieron tres reembolsos del mismo recibo.

4️⃣ Nuestro control de seguridad estaba sobreajustado. Comprobaba palabras como «devol». Los clientes nuevos escribieron «devuelvan» y el control bloqueó reembolsos legítimos. «Me he cargado el paragolpes» contiene «carg» y dejó pasar uno indebido.

5️⃣ Nos preocupaba agotar la cuota del modelo caro. El que se saturó fue el barato: 340 reintentos por límite de peticiones.

Lo que funcionó, medido con un protocolo registrado antes de gastar y 79 tickets que nadie había visto:

✅ Un router con criterios explícitos acierta lo mismo que Opus para todo (93,7 % frente a 93,7 %) por el 31 % del coste.
✅ Las acciones con efectos se controlan en la plataforma, antes de ejecutarse, no confiando en el modelo.
✅ Para coordinar tareas que comparten una clave clara basta un registro de acciones. No hace falta otro agente.

Todo el estudio costó menos de 10 $, con el tope impuesto en el propio código.

Artículo completo: [enlace a Medium]
Código, datos y errores en abierto: https://github.com/gvalverd/plataforma-agentica

#IA #AgentesIA #LLM #Claude #MLOps #Seguros
