"""Every mistake the checker can find, explained for the person who has to decide.

``why`` says what a listener or a library would notice; ``how`` what to do
about it. ``fix`` names the automatic correction (see fixes.py), when there is
one that cannot make the book worse. ``zedval`` names the equivalent tests of
ZedVal, the DAISY Consortium's validator, so both reports can be compared.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

ERROR, WARNING = "error", "warning"
CATEGORIES = {"files": "Archivos del libro", "times": "Tiempos", "sync": "Texto y voz", "sound": "Sonido",
              "navigation": "Índice y páginas", "data": "Datos del libro", "text": "Texto escrito",
              "house": "Costumbres de producción"}


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    severity: str
    title: str
    why: str
    how: str
    fix: str = ""
    zedval: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


_RULES = [
    # ------------------------------------------------------------- files
    Rule("file_damaged_zip", "files", ERROR, "Archivo dañado en la entrega",
         "Falta una parte del libro: nadie podrá abrir ese archivo.", "Pide de nuevo el libro al proveedor."),
    Rule("file_no_package", "files", ERROR, "Faltan los archivos que forman el libro",
         "Hay audio, pero ningún paquete DAISY ni EPUB: un reproductor de audiolibros no puede navegar ni mostrar el texto.",
         "Pide al proveedor el libro completo, con su archivo .opf (DAISY 3) o ncc.html (DAISY 2.02)."),
    Rule("file_xml", "files", ERROR, "Archivo que no se puede leer",
         "El archivo está mal escrito por dentro y el reproductor lo rechazará.",
         "Corrige la línea indicada o pide de nuevo el archivo.", zedval="*_isDtdValid"),
    Rule("file_dtd", "files", ERROR, "Archivo que no cumple la norma DAISY",
         "Usa elementos o atributos que la norma no permite ahí; algunos reproductores fallan y la biblioteca lo devuelve.",
         "Corrige la línea indicada en el programa que generó el libro.", zedval="*_isDtdValid"),
    Rule("file_missing", "files", ERROR, "Falta un archivo",
         "El libro nombra un archivo que no está en la entrega.",
         "Pide el archivo al proveedor. Si nada del libro lo usa, la corrección automática lo quita de la lista.",
         "manifest", "opf_mnfIntegrityExists"),
    Rule("file_unlisted", "files", ERROR, "Archivo usado que no está en la lista del paquete",
         "Al copiar el libro a un reproductor, lo que no está en la lista puede quedarse fuera.",
         "La corrección automática lo añade a la lista.", "manifest", "opf_mnfDTBmembers, opf_opfInManifest"),
    Rule("file_unused", "files", ERROR, "Archivo en la lista que el libro no usa",
         "La norma no lo permite: suele ser el audio completo o restos de otra versión.",
         "La corrección automática lo quita de la lista; el archivo no se borra.", "manifest", "opf_mnfDTBmembers"),
    Rule("file_stray", "files", WARNING, "Archivo sobrante",
         "Viaja con el libro, pero el libro ni lo nombra ni lo usa.", "Comprueba que no sea una versión antigua."),
    Rule("file_case", "files", ERROR, "Nombre de archivo mal escrito",
         "Windows lo abre igual, pero un reproductor distingue mayúsculas y no lo encontrará: esa parte no sonará.",
         "La corrección automática escribe el nombre exacto.", "references"),
    Rule("file_empty", "files", ERROR, "Archivo vacío", "El archivo está, pero no contiene nada.",
         "Pide de nuevo el archivo al proveedor."),
    Rule("file_manifest", "files", ERROR, "Lista del paquete mal construida",
         "El reproductor no puede saber qué archivos leer ni en qué orden.",
         "Corrige el archivo .opf en el programa que generó el libro.", zedval="opf_mnf*, opf_spn*"),
    Rule("file_name", "files", WARNING, "Nombre de archivo con espacios, tildes o signos",
         "Algunos reproductores no abren archivos con esos nombres.", "Usa solo letras sin tilde, números, guion y punto."),
    # ------------------------------------------------------------- times
    Rule("time_invalid", "times", ERROR, "Tiempo mal escrito",
         "El reproductor no sabe dónde empieza o acaba esa frase y la saltará.",
         "Escucha el fragmento y ajusta su principio y su final.",
         zedval="smil_clipBeginValue, smil_clipEndAfterclipBegin"),
    Rule("time_past_end", "times", ERROR, "Fragmento que acaba después de su audio",
         "El tiempo indicado no existe en el archivo de sonido: el reproductor puede pararse ahí.",
         "La corrección automática lo termina donde termina el audio.", "clips", "smil_clipEndBeforeEOF"),
    Rule("time_estimate", "times", ERROR, "Audio que parece más corto de lo que es",
         "Es de velocidad variable y no declara su duración: los validadores y algunos reproductores calculan mal su "
         "final y dan por perdidos los últimos fragmentos.",
         "Convierte el audio a velocidad constante.", "audio", "smil_clipEndBeforeEOF"),
    Rule("time_gap_voice", "times", ERROR, "Voz que nadie oirá",
         "Hay voz en el audio que ningún fragmento reproduce: el lector se la pierde sin saberlo.",
         "Escúchala. Si es parte del libro, inclúyela en el fragmento vecino; si es una toma sobrante, déjala fuera."),
    Rule("time_gap", "times", WARNING, "Silencio que el reproductor se salta",
         "La pausa está en el audio pero fuera de los fragmentos: las frases suenan pegadas.",
         "La corrección automática une los fragmentos.", "clips"),
    Rule("time_overlap", "times", WARNING, "Fragmentos que se pisan",
         "El final de una frase se oye otra vez al empezar la siguiente.",
         "La corrección automática los separa si se pisan menos de medio segundo; si no, escúchalo y ajústalo.",
         "clips"),
    Rule("time_totals", "times", ERROR, "Duraciones declaradas que no cuadran",
         "El reproductor muestra un tiempo equivocado y saltar a un minuto concreto lleva a otro sitio.",
         "La corrección automática las vuelve a sumar.", "times",
         "smil_metaAudioDtbTotElaAccurate, smil_metaDtbTotElaPresence, opf_xMetaTotTimeAccurate, "
         "opf_xMetaTotTimePresence"),
    # -------------------------------------------------------------- sync
    Rule("sync_no_text", "sync", ERROR, "Audio sin su texto",
         "El fragmento apunta a un texto que no existe: se oye, pero no se ve ni se resalta.",
         "Corrige la referencia en el programa que generó el libro.", zedval="smil_textSrcResolves"),
    Rule("sync_no_audio", "sync", ERROR, "Texto sin su audio",
         "El fragmento apunta a un archivo de sonido que no existe: el lector oirá un salto.",
         "Pide el archivo de audio al proveedor.", zedval="smil_audioSrcValue"),
    Rule("sync_link", "sync", ERROR, "Texto enlazado a un punto que no existe",
         "Al pulsar ese texto, el reproductor no sabe qué audio poner.",
         "Corrige la referencia en el programa que generó el libro.", zedval="dtbook_SmilRefResolves"),
    Rule("sync_unread", "sync", ERROR, "Texto que no se lee",
         "Está escrito en el libro, pero ningún audio lo lee: quien escucha se lo pierde.",
         "Comprueba si falta la grabación. Si el texto no debe leerse, no tendría que estar en el libro."),
    Rule("sync_silent", "sync", ERROR, "Fragmento sin voz",
         "Debería leerse un texto y solo hay silencio.", "Escúchalo y pide que se vuelva a grabar."),
    Rule("sync_cut", "sync", WARNING, "Corte en mitad de la voz",
         "El cambio de frase cae donde la voz sigue hablando: puede oírse media palabra al saltar de frase.",
         "Escúchalo y mueve el corte a la pausa más cercana."),
    Rule("sync_fast", "sync", WARNING, "Puede que falten palabras",
         "Hay mucho texto para tan poca voz, comparado con el resto del libro.",
         "Escúchalo con el texto delante."),
    Rule("sync_slow", "sync", WARNING, "Puede que sobren o se repitan palabras",
         "Hay mucha voz para tan poco texto, comparado con el resto del libro.",
         "Escúchalo con el texto delante."),
    Rule("sync_order", "sync", WARNING, "Se lee en otro orden",
         "La voz lee los textos en un orden distinto al escrito.", "Comprueba cuál de los dos es el correcto."),
    Rule("sync_none", "sync", ERROR, "Libro sin audio sincronizado",
         "Hay texto, pero nada lo une a una voz.", "Pide al proveedor la versión con audio."),
    # ------------------------------------------------------------- sound
    Rule("sound_damaged", "sound", ERROR, "Audio dañado",
         "El archivo tiene partes ilegibles: puede cortarse o no sonar.", "Pide de nuevo el archivo al proveedor."),
    Rule("sound_format", "sound", ERROR, "Formato que un reproductor DAISY puede no admitir",
         "La norma solo garantiza 44.100, 22.050 y 11.025 Hz, y un único formato en todo el archivo.",
         "Convierte el audio.", "audio"),
    Rule("sound_variable", "sound", WARNING, "Audio de velocidad variable",
         "Saltar dentro del audio es impreciso en muchos reproductores.", "Convierte el audio a velocidad constante.",
         "audio", "audio_mp3vbr"),
    Rule("sound_clipping", "sound", WARNING, "Sonido saturado",
         "El volumen supera el máximo y la voz suena rota.",
         "Escúchalo; hay que volver a generarlo con menos volumen."),
    Rule("sound_silence", "sound", WARNING, "Silencio demasiado largo",
         "El lector puede creer que el libro se ha parado.", "Escúchalo y comprueba si falta una frase."),
    Rule("sound_level", "sound", WARNING, "Volumen distinto al resto del libro",
         "El lector tendrá que cambiar el volumen al llegar a esta parte.", "Iguala el volumen al convertir el audio.",
         "audio"),
    Rule("sound_abrupt", "sound", WARNING, "Final brusco",
         "La voz llega hasta el último instante del archivo: puede faltar el final de la palabra.",
         "Escucha el final del archivo."),
    # -------------------------------------------------------- navigation
    Rule("nav_none", "navigation", ERROR, "Libro sin índice", "No se puede ir de un capítulo a otro.",
         "Pide al proveedor el archivo de navegación.", zedval="opf_mnfNcxCount"),
    Rule("nav_target", "navigation", ERROR, "Entrada del índice que no lleva a ningún sitio",
         "Al elegirla, el reproductor no se mueve o da un error.",
         "Corrige la referencia en el programa que generó el libro.", zedval="ncx_contentSrcFragmentResolves"),
    Rule("nav_counts", "navigation", ERROR, "Recuentos del índice que no cuadran",
         "El índice declara unos niveles o unas páginas que no son los que tiene.",
         "La corrección automática los vuelve a contar.", "navigation",
         "ncx_metaDtbDepth*, ncx_metaDtbtotPageCount*, ncx_metaDtbmaxPageNum*"),
    Rule("nav_order", "navigation", ERROR, "Orden del índice incorrecto",
         "Avanzar por el índice no sigue el orden del libro.", "La corrección automática lo vuelve a numerar.",
         "navigation", "ncx_playOrder*"),
    Rule("nav_heading", "navigation", WARNING, "Título que no está en el índice",
         "No se puede llegar a esa parte desde el índice.", "Comprueba si debería aparecer."),
    Rule("nav_label", "navigation", WARNING, "El índice no dice lo mismo que el título",
         "Quien navega oye un título y al llegar encuentra otro.",
         "Corrige el que esté mal en la pestaña Estructura."),
    Rule("nav_empty", "navigation", ERROR, "Entrada del índice sin nombre",
         "El lector oirá una entrada vacía.", "Escribe su nombre en la pestaña Estructura."),
    Rule("nav_page_repeated", "navigation", ERROR, "Página repetida",
         "Ir a esa página puede llevar al sitio equivocado.", "Comprueba la numeración con el libro impreso.",
         zedval="ncx_pageTargUniqValTypeComb"),
    Rule("nav_page_missing", "navigation", WARNING, "Páginas que faltan",
         "La numeración se salta páginas: no se podrá ir a ellas.", "Comprueba la numeración con el libro impreso."),
    Rule("nav_skippable", "navigation", ERROR, "Elementos que se pueden saltar, mal declarados",
         "El lector no podrá ocultar los números de página o las notas.",
         "La corrección automática completa lo que falta en el archivo de recursos; lo demás hay que corregirlo en el "
         "programa que generó el libro.", "resources",
         "resource_skipStructResEntry, ncx_smilCustomTestMatch, smil_ncxCustomTestMatch, dtbook_customTestMinimally"),
    # -------------------------------------------------------------- data
    Rule("data_missing", "data", ERROR, "Falta un dato obligatorio",
         "La biblioteca no puede catalogar el libro y lo devolverá.",
         "Escríbelo en la pestaña Datos. Lo que se deduce del propio libro se completa solo.", "data",
         "opf_Dc*Present"),
    Rule("data_invalid", "data", ERROR, "Dato mal escrito",
         "El dato está, pero no con la forma que exige la norma.", "Corrígelo en la pestaña Datos.", "data",
         "opf_Dc*Value, opf_xMeta*Value"),
    Rule("data_uid", "data", ERROR, "Identificadores distintos dentro del libro",
         "El reproductor cree que son libros diferentes y pierde las marcas del lector.",
         "La corrección automática usa en todos el del paquete.", "uid",
         "ncx_UidOpfUid, smil_metaDtbUidValue, dtbook_UidOpfUid"),
    Rule("data_title", "data", WARNING, "El título no es igual en todo el libro",
         "El lector ve un título en la estantería y otro al abrirlo.", "Corrígelo en la pestaña Datos."),
    # -------------------------------------------------------------- text
    Rule("text_encoding", "text", ERROR, "Letras estropeadas",
         "Hay tildes o eñes convertidas en signos raros: se leen mal en pantalla y en braille.",
         "Corrige el texto en la pestaña Escuchar."),
    Rule("text_empty_heading", "text", ERROR, "Título vacío", "Hay un título sin texto.",
         "Escribe el título o quítalo en el programa que generó el libro."),
    Rule("text_levels", "text", WARNING, "Nivel de título saltado",
         "Se pasa, por ejemplo, del nivel 1 al 3: la estructura confunde a quien navega por niveles.",
         "Comprueba la estructura del libro."),
    Rule("text_note", "text", ERROR, "Llamada a una nota que no existe",
         "Al pulsar la llamada no se abre ninguna nota.",
         "Corrige la referencia en el programa que generó el libro.", zedval="dtbook_idrefNote"),
    # -------------------------------------------------------------- house
    Rule("house_audio", "house", WARNING, "El audio no tiene el formato de producción",
         "Lo habitual en un audiolibro hablado es MP3 mono, 22.050 Hz y 96 kbit/s constantes.", "Convierte el audio.", "audio"),
    Rule("house_edges", "house", WARNING, "Falta silencio al principio o al final del audio",
         "Conviene un segundo de silencio antes y otro después de la voz. Aquí se avisa cuando hay menos de 0,9 s "
         "al principio o menos de 0,15 s al final, que es lo que cumple un libro leído por un profesional.",
         "Al convertir el audio se añade.", "audio"),
    Rule("house_sentences", "house", WARNING, "El texto no se sigue frase a frase",
         "El libro resalta párrafos enteros; se sigue mejor frase a frase.",
         "Pide al proveedor la sincronización por frases."),
    Rule("house_stylesheet", "house", WARNING, "Falta la hoja de estilo de DAISY",
         "dtbookbasic.css debe ir declarada justo después de la primera línea del texto.",
         "La corrección automática la añade.", "stylesheet"),
    Rule("house_indent", "house", WARNING, "Archivo escrito en una sola línea",
         "Estos archivos también los lee una persona: sangrados se revisan mejor.",
         "Pide al proveedor los archivos sangrados."),
    Rule("house_folders", "house", WARNING, "Libro repartido en carpetas",
         "Con todos los archivos en una sola carpeta el libro se copia y se revisa mejor.",
         "Pide al proveedor el libro sin carpetas."),
]
RULES = {rule.id: rule for rule in _RULES}
