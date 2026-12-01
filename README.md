# Publicador de Cam & Bay

Publica solo en **@cambaystore** las historias, posts, reels y carruseles de `calendario.csv`, con la API oficial de Instagram. No usa contraseñas ni herramientas pagas: corre gratis en GitHub Actions cada 15 minutos.

## Qué hay acá

| Archivo o carpeta | Para qué sirve |
|---|---|
| `calendario.csv` | Qué se publica, qué día y a qué hora (hora de Buenos Aires). |
| `media/` | Las imágenes (JPG) y los videos (MP4) que se publican. |
| `estado/registro.md` | **Lo que ya salió**, con enlace, y cualquier error. Es lo primero que hay que mirar. |
| `estado/estado.json` | Memoria del robot: qué publicó, qué venció, cuántas veces reintentó. No editar a mano. |
| `estado/token.enc` | La clave renovada, cifrada. Sin el secreto `IG_TOKEN` no sirve para nada. |
| `publicador/publicar.py` | El robot. |
| `.github/workflows/publicar.yml` | Le dice a GitHub que ejecute el robot cada 15 minutos. |

## Cómo decide qué publicar

- Publica todo lo que ya llegó a su hora y todavía no salió.
- Si se atrasó (por ejemplo, GitHub estuvo caído), publica igual si la demora es de hasta **6 horas** para historias y **24 horas** para posts, reels y carruseles. Si pasó más, la marca como **vencida** y no la publica, para que no salga una historia de "hoy" un día después.
- Si algo falla, lo reintenta en las corridas siguientes, hasta 3 veces, y anota el motivo en `estado/registro.md`.
- Nunca publica dos veces lo mismo: guarda en `estado/` cada paso antes de publicar.

## Instalación (una sola vez)

1. **Cuenta de Empresa.** En la app de Instagram de @cambaystore: Configuración y privacidad › Tipo de cuenta y herramientas. Tiene que decir *Empresa* (con *Creador*, las historias no se pueden publicar por la API).
2. **App de Meta.**
   1. Entrá a <https://developers.facebook.com> con tu propio Facebook y, si te lo pide, registrate como desarrollador (es gratis).
   2. *Mis apps* › *Crear app*. Nombre: `Publicador Cam&Bay`. Caso de uso: **Administrar mensajes y contenido en Instagram** (*Manage messaging & content on Instagram*). Si pregunta por un portfolio comercial, elegí no conectar ninguno.
   3. En la app, abrí **Instagram › Configuración de la API con inicio de sesión de Instagram** (*API setup with Instagram login*).
   4. En los permisos del caso de uso, verificá que esté **`instagram_business_content_publish`**. Si no está, agregalo.
   5. En *Generar tokens de acceso* (*Generate access tokens*) tocá **Agregar cuenta** e iniciá sesión con @cambaystore. Si aparece una invitación de evaluador, aceptala en instagram.com › Configuración › Apps y sitios web › Invitaciones de evaluador.
   6. Al lado de cambaystore tocá **Generar token**, iniciá sesión y copiá la clave.
3. **Guardar la clave en GitHub.** En este repositorio: *Settings › Secrets and variables › Actions › New repository secret*. Nombre: `IG_TOKEN`. Valor: la clave. Nunca la pegues en un archivo ni en un chat: este repositorio es público.
4. **Probar.** *Actions › Publicar en Instagram › Run workflow*, modo **prueba**. Revisa la clave, el tipo de cuenta, el permiso para publicar y los archivos, y deja lista la próxima publicación **sin publicarla**. El resultado aparece en el resumen de esa ejecución.

Desde ahí, publica solo.

## Día a día

- **Ver qué salió:** `estado/registro.md`.
- **Pausar todo:** *Actions › Publicar en Instagram › ⋯ › Disable workflow* (y *Enable* para volver).
- **Sacar una publicación:** borrá su fila en `calendario.csv`.
- **La clave** se renueva sola una vez por semana. Si el registro o un mail de GitHub dicen que *la clave de acceso no funciona*, generá una nueva (paso 2.6) y reemplazá el secreto `IG_TOKEN`.

## El calendario

`calendario.csv` tiene una fila por publicación:

| Columna | Qué va |
|---|---|
| `id` | Un nombre único, por ejemplo `2026-12-02-historia-salero`. |
| `fecha` | `AAAA-MM-DD`. |
| `hora` | `HH:MM`, hora de Buenos Aires. |
| `tipo` | `historia`, `post`, `reel` o `carrusel`. |
| `archivos` | Ruta del archivo, por ejemplo `media/2026-12/historia_salero.jpg`. En un carrusel, de 2 a 10 imágenes separadas por `\|`. |
| `texto` | El texto de la publicación. Las historias no llevan texto: va dentro de la imagen. |
| `portada_ms` | Solo para reels y opcional: en qué milisegundo del video está la portada. |

## Límites (son de Instagram, no del robot)

- Las historias se publican sin stickers: ni enlace, ni encuestas, ni preguntas, ni música.
- Imágenes en JPG (4:5 para el feed, 9:16 para historias); videos en MP4 (H.264, AAC). Cada archivo, menos de 20 MB.
- Hasta 100 publicaciones por día.
