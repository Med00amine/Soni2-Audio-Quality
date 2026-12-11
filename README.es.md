# Soni2 Audio Quality

[English](README.md)

Prueba audiolibros de cualquier proveedor antes de entregarlos: recibe la carpeta o el ZIP, reconoce cómo está hecho,
escucha todo el audio, enseña los errores, deja oírlos junto al texto, los corrige y devuelve el libro corregido.

Es un proyecto independiente. Funciona en el propio ordenador, sin servicios de pago ni conexión a internet.

## Abrirlo

Doble clic en `Abrir Soni2 Audio Quality.bat`, o bien:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m audio_quality.server --open
```

Se abre en <http://localhost:8040>. Sin la página: `python -m audio_quality libro.zip [--fix] [--audio] [--out corregido.zip]`.

## El recorrido de un libro

1. **Recibir**: carpeta, ZIP, o carpeta con un ZIP dentro. El original no se toca; se trabaja en una copia.
2. **Abrir** y **reconocer**: DAISY 3, DAISY 2.02, EPUB 3 con audio, o una carpeta de audios sueltos.
3. **Escuchar**: cada audio entero, para medir voz, silencios, volumen y daños.
4. **Comprobar**: archivos, tiempos, texto y voz, sonido, índice y páginas, datos y texto, según la norma DAISY.
5. **Corregir**: lo automático de una vez, y a mano los cortes, el texto, el índice y los datos. Todo se puede deshacer.

## Qué no hace

- Solo juzga la norma DAISY. Con `--profile casa`, en la línea de órdenes, mira además costumbres de producción: audio
  mono a 22050 Hz, silencio en los extremos, texto frase a frase.
- No entiende las palabras. Sospecha que falta o sobra texto por el ritmo de la voz, pero una persona tiene que escuchar.
- Solo corrige DAISY 3. Los otros formatos los prueba.
- No sustituye a ZedVal, el validador oficial: pásalo también antes de entregar.
- No tiene usuarios ni contraseñas, y solo atiende a este ordenador. Para ponerlo en una red hace falta delante algo que
  pida identificarse; después, `AUDIO_QUALITY_HOST` dice dónde escucha y `AUDIO_QUALITY_SITES` qué nombres acepta.

## Cómo está hecho

| | |
|---|---|
| `audio_quality/intake.py` | abre lo recibido y busca el libro |
| `audio_quality/book.py`, `xmlio.py` | leen cualquier formato en un mismo modelo |
| `audio_quality/sound.py`, `mp3.py` | miden el audio |
| `audio_quality/checks.py`, `catalogue.py` | las comprobaciones y su explicación |
| `audio_quality/fixes.py` | las correcciones |
| `audio_quality/store.py` | los libros, sus cambios y cómo deshacerlos (en `data/`) |
| `audio_quality/server.py`, `report.py` | la web y el informe |
| `web/` | la página: sin compilación ni dependencias |
| `tests/` | `python -m pytest`; fabrican sus propios libros |

Variables: `AUDIO_QUALITY_PORT` (8040), `AUDIO_QUALITY_DATA` (carpeta de trabajo), `FFMPEG_PATH`.

La letra es Atkinson Hyperlegible, del Braille Institute (licencia OFL en `web/fonts/LICENSE.txt`).
