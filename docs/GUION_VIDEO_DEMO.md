# Guion para el video de PaperAudit

Duración sugerida: 2–3 minutos. Graba la interfaz en español o inglés; ambas lenguas están permitidas por el hackathon.

## 0:00–0:20 | Problema y propuesta

**En pantalla:** portada de PaperAudit.

**Voz:** «PaperAudit revisa artículos científicos y contrasta sus afirmaciones con el PDF, los datos, el código y los suplementos que se proporcionen. Cada conclusión conserva la ruta a su evidencia. Cuando la evidencia no alcanza, el sistema lo indica en vez de adivinar».

## 0:20–0:35 | Acceso seguro

**En pantalla:** pantalla inicial de clave OpenAI. No grabes ni muestres una clave real; usa una toma preparada sin escribirla o una clave ficticia rechazada.

**Voz:** «La aplicación valida la clave de OpenAI antes de entrar. La clave se conserva en memoria en esta pestaña y el servidor restaura su valor anterior cuando termina la auditoría. Nunca se incluye en el repositorio ni en el Writeup».

## 0:35–0:55 | Carga secuencial

**En pantalla:** sube una carpeta o ZIP con un artículo y sus archivos disponibles; muestra la vista previa y la estructura detectada.

**Voz:** «Se puede revisar un artículo a la vez. El sistema detecta el PDF y los archivos complementarios disponibles. La auditoría sigue las etapas de indexación, verificación de datos y código, redacción del dossier y revisión de citas».

## 0:55–1:20 | Ejecución real

**En pantalla:** inicia la auditoría y deja visible la vista de ejecución mientras está trabajando. Espera el estado completado antes de abrir un dossier.

**Voz:** «El progreso muestra el estado real de cada artículo. Los dossiers no se habilitan hasta que la ejecución termina; así no se confunde un resultado anterior con un trabajo todavía en curso».

## 1:20–1:55 | Evidencia trazable

**En pantalla:** abre un paper terminado, muestra resumen, afirmaciones, veredictos y el inspector de evidencia. Abre una cita para ver archivo, página/sección, fragmento literal y PDF.

**Voz:** «Cada afirmación principal recibe uno de los veredictos de la rúbrica: Verified, Contradicted o Cannot be assessed. Al abrir una cita se ve el archivo, la ubicación y el texto de origen. Si los números de la afirmación no coinciden con la cita, la verificación determinista la rebaja en lugar de darla por válida».

## 1:55–2:20 | Datos, código y límites

**En pantalla:** enseña las comprobaciones cuantitativas, datos/código y brechas de información del dossier.

**Voz:** «PaperAudit separa errores documentados, posibles inconsistencias, información faltante y limitaciones de diseño. Distingue los cálculos repetidos por el sistema de una reproducción completa del código original; lo que no puede ejecutar queda declarado como no reproducido».

## 2:20–2:40 | Colección y reproducibilidad

**En pantalla:** colección terminada, resumen global; después README (resultados medidos y "Cómo reproducir").

**Voz:** «Al completar la colección, se genera un resumen transversal. El repositorio incluye instrucciones de instalación y ejecución en un comando, el modelo y proveedor, el costo y tiempo medidos, y un fallo documentado con su corrección. En esta prueba de cinco artículos, la corrida pagada tomó 94,8 segundos de pared y el costo estimado fue USD 0,102502; el tiempo y el costo dependen del proveedor».

## Lista antes de grabar

- Usa una colección que tengas permitido mostrar y redistribuir en el video; las reglas prohíben redistribuir los datos del concurso a personas que no participan.
- No muestres claves, rutas privadas, datos personales ni credenciales.
- Graba una ejecución que llegue realmente a `Completada` y muestra el dossier generado en esa misma corrida.
- Muestra una cita concreta y deja legible su ubicación y fragmento de evidencia.
- No presentes las métricas de comparación automática con OpenCode como una puntuación oficial: son emparejamientos heurísticos.
- Incluye el enlace al repositorio público y al video en los campos de `Project links` del Writeup.
