# RecuerdaDoc 💊

App web instalable (PWA) que **avisa con notificaciones en el celular** cuando toca tomar cada medicamento. Es gratis: no usa WhatsApp, SMS, llamadas ni APIs de pago. Las notificaciones las entrega el propio navegador con el estándar Web Push.

## Qué hace
- **Medicamentos:** nombre, indicaciones y horas. Hay atajos para "2 veces al día", "cada 8 h", etc., y una duración opcional (7 días, 30 días, sin fin).
- **Ciclo de cada toma** (los medicamentos de la misma hora van juntos en un solo aviso):
  1. **Aviso** a la hora: «Es hora de tomar…». Suena una vez.
  2. **Margen** de 10 min para tomarlo (`GRACE_MINUTES`). Si confirma antes, termina ahí.
  3. **Reconfirmación:** con la app abierta, una alarma con tono y vibración que **no se corta** hasta que la persona **marca cuál medicamento tomó**, uno por uno; solo se puede posponer 10 min. Con la app cerrada, una notificación que se repite cada 3 min (`CONFIRM_REPEAT_MINUTES`), 3 veces (`MAX_CONFIRMATIONS`).
  4. **Cuidador:** si no confirma, recibe la alerta y la toma queda como «No confirmada» (unos 19 min después de la hora).
  - Con un solo medicamento, la notificación trae el botón «✅ Tomé Losartán…», que confirma sin abrir la app (en Android y ordenador).
- **Sonido propio:** con la app abierta suena un tono agradable (Campanitas, Marimba o Suave), con vibración en Android. Se elige en *Ajustes*.
- **🛟 Seguro sin internet: el calendario del teléfono.** El botón «Agregar a mi calendario» (en *Medicamentos*) descarga un `.ics` con un evento diario y una alarma por cada hora. El calendario avisa aunque no haya internet o el servidor esté caído. La app pide actualizarlo cada vez que cambian los medicamentos, y el panel `/admin` muestra quién lo tiene al día.
- **🛡️ Asegura tus avisos** (en *Ajustes*): guía paso a paso según el teléfono (Android, Samsung, iPhone u ordenador) para que el sistema no silencie ni retrase los avisos: batería sin restricciones, excepciones de «No molestar», banners persistentes. La web no puede pedir permiso de segundo plano; solo puede indicar qué ajustes tocar. En *Hoy* aparece un recordatorio hasta completarla.
- **🔆 Modo alarma (pantalla encendida):** con la app abierta, la pantalla no se apaga y la alarma siempre puede sonar. Pensado para un celular o tablet en la mesa de noche, conectado al cargador.
- **👨‍👩‍👧 Familia (varios familiares a la vez):**
  - **Acompañar a alguien:** «+ Agregar a una persona» → cargas sus remedios → «Enviar su enlace». La persona abre el enlace, ve sus remedios listos y solo pulsa **«Sí, empezar»**. El enlace es de un solo uso.
  - **Invitar a la familia:** un enlace válido 7 días que pueden usar **varios familiares** (por ejemplo, en el grupo de WhatsApp de la familia).
  - Todos los familiares reciben la alerta, con el remedio, la hora programada, cuánto tiempo lleva sin confirmar y cuántos avisos se enviaron.
- **Modo fácil para personas mayores:** letra y botones grandes, confirmaciones grandes en lugar de los cuadros del navegador.
- **Agregar un remedio en 4 pasos:** qué remedio, hora de la primera toma, cuántas veces al día (la app **calcula el horario**) y por cuánto tiempo (siempre, 5, 7, 10, 15, 30 días u otro).
- **«¿Cómo funciona?»:** qué pasa con la app abierta o cerrada, qué ve la familia, dónde están los datos y por qué un aviso puede retrasarse.
- **Pantalla Hoy:** lista de tomas con su estado (pendiente, es la hora, tomada, no confirmada).
- **Sin contraseñas:** cada dispositivo guarda un token secreto. Se puede pausar o borrar todo desde Ajustes.

## Panel de administración (`/admin`)
Abre `https://TU_DIRECCION/admin` y entra con la clave de administrador. La primera vez que arranca, el servidor la genera y la guarda en `data/admin.key`; para verla:
```bash
cat data/admin.key
```
También puedes fijar la tuya con `ADMIN_KEY=...` en `.env`.

Desde el panel puedes:
- Ver todos los usuarios: medicamentos activos, si tienen los avisos activados, su cuidador y el % de tomas confirmadas en los últimos 7 días.
- **Crear un usuario** y obtener su **enlace de acceso** (`/?acceso=...`) para enviárselo por WhatsApp. Al abrirlo en su teléfono, entra directo a su cuenta, sin contraseña.
- Generar un **enlace nuevo** si la persona perdió el teléfono; el anterior deja de funcionar.
- Agregar o quitar medicamentos, asignar un cuidador, pausar los recordatorios, ver el historial de tomas y borrar al usuario.

⚠️ La clave de administrador y los enlaces de acceso son como llaves: no los publiques.

## Ejecutar en tu Mac
```bash
~/Library/Python/3.9/bin/uv venv --python 3.12 .venv
~/Library/Python/3.9/bin/uv pip install --python .venv -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000 --proxy-headers --forwarded-allow-ips '*'
```
(`--proxy-headers` hace que, detrás de un túnel o proxy HTTPS, los enlaces generados usen `https://`.)
Abre **http://localhost:8000** en Chrome o Safari. En `localhost` las notificaciones funcionan sin HTTPS.

Tests:
```bash
.venv/bin/python -m pytest -q
```

## Probar en el celular (gratis)
El celular necesita una dirección **HTTPS**. La forma más rápida es un túnel gratuito de Cloudflare, sin cuenta:
```bash
cloudflared tunnel --url http://localhost:8000
```
Te da una URL `https://xxxx.trycloudflare.com`. Ábrela en el celular:
- **Android (Chrome):** pulsa "Activar avisos". Si quieres, *menú ⋮ → Instalar app*.
- **iPhone (Safari, iOS 16.4 o superior):** *Compartir ⬆️ → Añadir a pantalla de inicio*, abre la app desde ese ícono y pulsa "Activar avisos". Si no se instala así, iOS no entrega notificaciones web.

⚠️ La URL del túnel cambia cada vez que lo reinicias, y los avisos quedan ligados a esa URL. Para uso real necesitas una dirección fija (siguiente sección).

## Desplegar gratis: GitHub + Vercel + Supabase

```
GitHub (código) ──se publica solo──► Vercel (app + API con HTTPS)
                                          ▲              │
                   cada minuto «¿hay avisos?»            │ datos
                                          │              ▼
                                Supabase (Postgres + reloj pg_cron)
```
**El seguro:** el calendario del teléfono sigue avisando aunque Vercel o Supabase fallen. La app pide actualizarlo cada vez que cambian los medicamentos, y el panel `/admin` muestra quién lo tiene al día.

### 1. Claves (una sola vez)
```bash
.venv/bin/python -m scripts.generar_claves
```
Crea `.env.produccion`, que git ignora y solo tu usuario puede leer. **No lo subas a ningún sitio ni lo compartas.**

### 2. Supabase (base de datos)
1. Crea una cuenta en supabase.com y un proyecto nuevo. Elige la región **South America (São Paulo)** y guarda la contraseña de la base de datos en tu gestor de contraseñas.
2. Pulsa **Connect** y copia la cadena del **Transaction pooler** (puerto **6543**). Pon la contraseña en lugar de `[YOUR-PASSWORD]`.
3. Pega esa cadena en `DATABASE_URL` dentro de `.env.produccion`. Pon también tu correo en `VAPID_SUBJECT`.

### 3. GitHub (código)
1. Crea un repositorio **privado** vacío llamado `recuerdamed`.
2. Súbelo:
   ```bash
   git remote add origin https://github.com/TU_USUARIO/recuerdamed.git
   git push -u origin main
   ```

### 4. Vercel (app)
1. En vercel.com → **Add New → Project**, importa el repositorio de GitHub.
2. En **Environment Variables**, añade **cada línea** de `.env.produccion` (nombre = valor).
3. Pulsa **Deploy**. Obtendrás una dirección `https://recuerdamed-xxxx.vercel.app`.
4. Comprueba que funciona: `https://TU-APP.vercel.app/api/salud` debe responder `{"ok": false, ...}`. Es lo esperado, porque el reloj aún no está activo.

### 5. Reloj de recordatorios (Supabase)
1. Abre `supabase/reloj.sql` y reemplaza `TU-APP.vercel.app` y `TU_CRON_SECRET` (el valor está en `.env.produccion`).
2. Pégalo en Supabase → **SQL Editor** y pulsa **Run**.
3. Al minuto, `https://TU-APP.vercel.app/api/salud` debe responder `"ok": true`, y el panel `/admin` mostrará «✅ Recordatorios funcionando».

### 6. Comprobar la seguridad de los datos
La app activa **RLS** en todas sus tablas: nadie puede leerlas con la API pública de Supabase, y la app entra como dueña de la base de datos. En Supabase → **Table Editor**, cada tabla debe aparecer con **RLS enabled**.

### Notas
- Supabase gratis pausa los proyectos con una semana de inactividad. El reloj cada minuto cuenta como actividad, pero no hay garantía oficial: el plan de pago la elimina.
- Hasta donde sabemos, el plan gratuito de Vercel es para uso personal y no comercial. Revísalo si RecuerdaDoc va a ser un negocio.
- Los usuarios que creaste en tu Mac (`data/recuerdamed.db`) **no se copian solos** a Supabase.

## Alternativa: tu propio servidor 24/7
Necesita **un proceso siempre encendido** (el que envía los avisos) y una **carpeta `data/` persistente**, donde viven la base de datos y las claves de notificación. Opciones:
- **Un equipo de casa siempre encendido** (Mac, PC o Raspberry Pi) + Cloudflare Tunnel con nombre fijo. Es gratis con un dominio propio.
- **Una máquina virtual gratuita o barata** (por ejemplo los niveles gratuitos de algunos proveedores de nube) con Docker:
  ```bash
  docker build -t recuerdamed .
  docker run -d --restart unless-stopped -p 8000:8000 -v $(pwd)/data:/app/data --env-file .env recuerdamed
  ```
  y un proxy con HTTPS delante (Caddy lo configura automáticamente).

Evita los planes gratuitos que "duermen" la app cuando no hay visitas: mientras duerme no se envían avisos.

## Configuración (`.env`, opcional)
| Variable | Por defecto | Qué hace |
|---|---|---|
| `VAPID_SUBJECT` | `mailto:recordatorios@example.com` | Contacto para los servicios de push. **Pon tu correo**: Apple lo exige. |
| `DEFAULT_TIMEZONE` | `America/Bogota` | Zona horaria si el navegador no envía la suya |
| `GRACE_MINUTES` | 10 | Margen tras el aviso para tomar el medicamento |
| `CONFIRM_REPEAT_MINUTES` | 3 | Cada cuánto se repite la reconfirmación |
| `MAX_CONFIRMATIONS` | 3 | Reconfirmaciones antes de alertar al cuidador |
| `SNOOZE_MINUTES` | 10 | "Recuérdame en…" |

## Estructura
| Archivo | Responsabilidad |
|---|---|
| `app/main.py` | API (FastAPI) y servidor del frontend |
| `app/reminders.py` | Motor: aviso → repetición → cuidador (corre cada 30 s) |
| `app/calendar_ics.py` | Exporta los medicamentos al calendario del teléfono (.ics con alarmas) |
| `app/admin.py` | API del panel de administración (`/api/admin/...`, protegida con la clave) |
| `app/accounts.py` | Tokens de acceso y borrado de cuentas |
| `app/push.py` | Envío Web Push y claves VAPID (se generan solas en `data/`) |
| `app/scheduling.py` | Horarios, zonas horarias y generación de tomas |
| `app/models.py` | Personas, suscripciones, medicamentos y tomas |
| `vercel.json` | Configuración de Vercel (detecta la app FastAPI en `app/main.py`) |
| `supabase/reloj.sql` | Reloj de recordatorios (pg_cron) para Supabase |
| `scripts/generar_claves.py` | Genera las claves de producción en `.env.produccion` |
| `app/static/admin.*` | Panel de administración |
| `app/static/` | Frontend: `index.html`, `app.js`, `app.css`, `sw.js` (service worker), manifest e íconos |
| `_version_whatsapp/` | Versión anterior con WhatsApp + Claude + llamadas (no se usa; queda de referencia) |

## Limitaciones conocidas
- El calendario no registra si se tomó el medicamento ni avisa al cuidador: para eso están las notificaciones de la app.
- Al cambiar un horario hay que borrar los eventos «💊» antiguos del calendario y volver a agregarlos.
- iPhone necesita la app instalada en la pantalla de inicio y no muestra botones en la notificación.
- Si el usuario borra los datos del navegador, pierde el acceso a su cuenta (no hay contraseña). Por eso conviene tener un cuidador vinculado.
- Las notificaciones dependen de que el sistema del teléfono no las bloquee: modo ahorro de batería, "No molestar".
