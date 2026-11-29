# RecuerdaMed 💊

Recordatorios de medicamentos por **WhatsApp** y **llamada**. El paciente (o su cuidador) envía una foto de la fórmula médica al número de WhatsApp, Claude la lee, el usuario confirma lo que se entendió y el sistema avisa en cada toma.

## Cómo funciona

```
Foto de la receta ──► WhatsApp Cloud API ──► /webhooks/whatsapp
                                                 │
                     Claude (visión + JSON) ◄────┘  extrae medicamento, dosis, frecuencia, duración
                                                 │
            "¿Es correcto?"  [Confirmar] [Corregir] [Cancelar]
                                                 │
                         Medicamentos + tomas programadas (SQLite/Postgres)
                                                 │
   cada minuto ─► hora de la toma ─► WhatsApp  [✅ Ya la tomé] [⏰ En 10 min]
                     +15 min sin respuesta ─► llamada Twilio ("marque 1")
                     +15 min sin respuesta ─► alerta al cuidador, la toma queda como "no tomada"
```

- **La foto no se guarda.** Se descarga, se procesa en memoria y solo quedan los datos extraídos.
- **Nada se programa sin confirmar.** Los medicamentos dudosos se marcan con ⚠️, y el usuario puede corregir en lenguaje natural ("el losartán es a las 9 pm").
- Los medicamentos "si hay dolor" (PRN) no generan recordatorios.
- **Consentimiento explícito** antes de tratar datos de salud (Ley 1581 de 2012, Habeas Data). El comando `BORRAR` elimina los datos.

### Comandos de WhatsApp
| Mensaje | Qué hace |
|---|---|
| *(foto o PDF)* | Lee la receta |
| `Losartán 50 mg cada 12 horas` | Indicaciones escritas a mano |
| `HOY` | Tomas de hoy y su estado |
| `MEDICAMENTOS` | Tratamientos activos |
| `LISTO` | Confirma la última toma |
| `CUIDADOR +57 300 123 4567` | El paciente añade a un familiar que recibe alertas |
| `PACIENTE +57 300 123 4567 Nombre` | El cuidador da de alta a la persona que cuida (al enviar una foto se le pregunta para quién es) |
| `PAUSAR` / `REACTIVAR` | Detiene o reanuda los recordatorios |
| `BORRAR` | Elimina todos los datos |

## Desarrollo local

```bash
~/Library/Python/3.9/bin/uv venv --python 3.12 .venv   # el SDK de Anthropic requiere Python ≥ 3.10
~/Library/Python/3.9/bin/uv pip install --python .venv -r requirements.txt
cp .env.example .env     # con DRY_RUN=true no hace falta Meta ni Twilio
.venv/bin/python -m pytest -q
.venv/bin/uvicorn app.main:app --reload
```

Para recibir webhooks reales en local, expón el puerto con `ngrok http 8000` y pon esa URL en `PUBLIC_BASE_URL`.

## Puesta en marcha con servicios reales

### 1. Claude
Crea una API key en platform.claude.com y ponla en `ANTHROPIC_API_KEY`. Modelo por defecto: `claude-opus-5-5`, con *fallback* automático del servidor si un filtro de seguridad rechaza la petición.

### 2. WhatsApp Cloud API (Meta)
1. Crea una app de tipo *Business* en developers.facebook.com y añade el producto **WhatsApp**.
2. Registra un número (no puede tener WhatsApp personal activo) y verifica el negocio en Meta Business Manager para salir del modo de prueba.
3. Crea un **token permanente** con un *System User* (`whatsapp_business_messaging`, `whatsapp_business_management`). Ponlo en `WHATSAPP_TOKEN`, junto con `WHATSAPP_PHONE_NUMBER_ID` y `WHATSAPP_APP_SECRET` (*App settings > Basic*).
4. Webhook: URL `https://TU_DOMINIO/webhooks/whatsapp`, *verify token* = `WHATSAPP_VERIFY_TOKEN`, y suscríbete al campo `messages`.
5. **Plantillas** (categoría *Utility*, idioma *Spanish* `es`). Son obligatorias para escribir a alguien que no ha enviado mensajes en las últimas 24 h:

**`recordatorio_medicamento`**
> Hola {{1}}, es hora de tomar tu medicamento: {{2}}. ¿Ya lo tomaste?

Botones de respuesta rápida: `Ya la tomé`, `En 10 min`

**`alerta_cuidador`**
> {{1}} no ha confirmado la toma de {{2}} programada a las {{3}}. Te recomendamos comunicarte con esta persona.

Botón de respuesta rápida: `Ya la tomó`

Dentro de la ventana de 24 h el bot usa mensajes interactivos normales, que no necesitan plantilla y son más baratos.

### 3. Twilio Voice
1. Compra un número con capacidad de voz. Para Colombia, un número local +57 tiene mejor tasa de respuesta que uno de EE. UU.
2. Rellena `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` y `TWILIO_FROM_NUMBER`. Twilio llama a `PUBLIC_BASE_URL/voice/dose/{id}`; las peticiones se validan con la firma `X-Twilio-Signature`.
3. Voz por defecto: `Polly.Mia-Neural` (es-MX). Se puede cambiar con `TWILIO_VOICE` y `TWILIO_LANGUAGE`.

### 4. Despliegue
```bash
docker build -t recuerdamed .
docker run --env-file .env -p 8000:8000 recuerdamed
```
Usa **un solo proceso**, porque el planificador (APScheduler) vive dentro de la app. Para producción usa Postgres (`DATABASE_URL=postgresql+psycopg://...`). Si necesitas varias réplicas, mueve `reminders.tick` a un cron o worker aparte.

## Estructura
| Archivo | Responsabilidad |
|---|---|
| `app/main.py` | FastAPI: webhooks de WhatsApp y Twilio, planificador |
| `app/conversation.py` | Flujo del bot: consentimiento, recetas, botones, comandos |
| `app/extraction.py` | Lectura de recetas con Claude (salida JSON estructurada) |
| `app/scheduling.py` | Posología → horarios → tomas (zona horaria del paciente) |
| `app/reminders.py` | Escalada WhatsApp → llamada → cuidador |
| `app/whatsapp.py`, `app/voice.py` | Clientes de Meta y Twilio |
| `app/models.py` | Tablas: personas, recetas, medicamentos, tomas |

## Pendiente antes de producción
- Migraciones con Alembic (ahora se usa `create_all`).
- Revisión legal del texto de consentimiento y de la política de datos (datos sensibles, Ley 1581, registro ante la SIC).
- Cifrado en reposo de la base de datos y backups.
- Panel web para cuidadores y para ver la adherencia.
- Avisar cuando un tratamiento está por terminar (para pedir la renovación de la fórmula).
