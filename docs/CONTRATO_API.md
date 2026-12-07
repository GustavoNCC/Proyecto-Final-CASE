# Contrato nodo ↔ servidor central (Equipo 2 ↔ Equipo 3)

**Estado: VIGENTE.** Aceptado por el Equipo 3 (documento «Respuesta al contrato de
API del Equipo 2», 4 dic 2026) y **elegido como definitivo el 4 dic a las 15:17:
`/api/v1`, HTTPS en 8443 y token por nodo.** La «Guía de Integración» con
`/access/node` en HTTP 8000 queda descartada (el nodo la sigue soportando con
`api = "guia"` solo por compatibilidad). **Implementado por el Equipo 3** en
`server/api.py` (rama principal del 5 dic, 20:40), incluidas las órdenes para la app
(sección 4) y la presencia por puerta (sección 5) que pidió el Equipo 4. El nodo está
programado contra él y `servidor_simulado/` sigue las mismas reglas.

## Acuerdos del 4 de diciembre

| # | Tema | Acuerdo |
|---|---|---|
| 1 | Rutas y puerto | `/api/v1/access-requests`, `/api/v1/events/sync`, `/api/v1/health` en **8443 con HTTPS**, `servidor-central.local`. `requestId` se guarda como `event_id` |
| 2 | Autenticación | **TLS mutuo + token Bearer, uno por nodo.** El servidor saca el `node_id` de la credencial; `X-Node-Id` y `nodeId` solo se comparan (si no coinciden, 403). Cada credencial solo puede pedir **su** puerta (403). Si el mTLS no está listo para la demo, el token sí es obligatorio |
| 3 | Resultados físicos | Se aceptan como eventos aparte. **Listas cerradas** (otro valor = 400): `result` ∈ authorized, no permission, not recognized, system error, door opened, interlock blocked, opening failed, no presence; `accessMethod` ∈ buttons, GUI, facial, mobile |
| 4 | `node_id` | Migración 005 agrega `access_attempts.node_id`, llenado desde la credencial |
| 5 | Órdenes para la app | **Long-poll de la sección 4**, implementado por el Equipo 3 el 5 dic (pedido 3.1/2.1 del Equipo 4) |
| 7 | Presencia por puerta | `POST /api/v1/nodes/{nodeId}/presence` (sección 5), implementado por el Equipo 3 el 5 dic (pedido 3.3/2.3 del Equipo 4) |
| 8 | Falla de base de datos | El Equipo 3 responde **`503`** (el nodo lo trata como sin conexión) |
| 9 | Alarma | `alarm active` en la lista cerrada de resultados físicos (Equipo 3, 6 dic, commit `0a3b304`) |
| 10 | Órdenes sin ack | El Equipo 3 las vence a los **30 s** y marca `opening failed`; el nodo no ejecuta una orden que esperó más de **25 s** (la confirma como `opening failed`) |
| 6 | Claves y rostros | El servidor no los recibe; solo el `identifier` verificado de un nodo autenticado |
| — | Respuesta tardía | Si un evento sincronizado choca con la solicitud en línea que el servidor ya registró (mismo nodo y puerta), se responde en `confirmed`, no `EVENT_ID_CONFLICT`. Vale la fila del servidor |

Cómo reacciona el nodo a los códigos HTTP: `200` decisión; `400` datos
inválidos (no reintenta); **`401/403` credencial rechazada o puerta ajena: no
abre y conserva todos los eventos** hasta que se corrija la configuración; `5xx` o
sin respuesta: sin conexión.

## Una Raspberry, dos nodos (4 dic)

Con una sola Raspberry para las dos puertas, **siguen siendo dos nodos para el
servidor**: `nodo-exterior` y `nodo-interior`, cada uno con su token y su puerta.
Las solicitudes de las dos puertas llegan desde la **misma IP**, así que el
servidor debe identificar al nodo por el token o el certificado, como ya se acordó,
y no por la dirección IP. La Raspberry guarda los dos tokens y, para TLS mutuo,
los dos certificados de cliente.

**Actualización (5 dic):** la parte física es el código del Equipo 1 sin cambios
(`equipo1/`). Los resultados físicos salen de su `Antecamara.solicitar_apertura()`:

| Equipo 1 | `result` enviado |
|---|---|
| `ABIERTO`, `YA_ABIERTA` | `door opened` |
| `BLOQUEADO_INTERBLOQUEO` | `interlock blocked` |
| `BLOQUEADO_SIN_PRESENCIA` (la interior solo abre con alguien en la antecámara) | `no presence` |
| `BLOQUEADO_ALARMA` | `alarm active` (el Equipo 3 lo agregó a su lista cerrada el 6 dic; antes iba como `interlock blocked`) |
| `FALLA` | `opening failed` |

## Certificados y tokens

`despliegue/generar_certificados.sh [carpeta] [IP del servidor]` genera la CA del
laboratorio, el certificado del servidor (`servidor-central.local`, `localhost` y la
IP indicada), un certificado cliente por nodo para el TLS mutuo y un token aleatorio
por nodo (`tokens.txt`).

| Archivo | Servidor (Equipo 3) | Nodo exterior | Nodo interior |
|---|---|---|---|
| `ca.pem` | ✓ (para verificar a los nodos) | ✓ | ✓ |
| `servidor-central.pem/.key` | ✓ | | |
| `nodo-exterior.pem/.key` | | ✓ | |
| `nodo-interior.pem/.key` | | | ✓ |
| Token de cada nodo | hash de ambos | el suyo | el suyo |
| `ca.key` | no se copia a ningún equipo; la guarda quien administre la CA | | |

Si el servidor no anuncia `servidor-central.local` por mDNS, en cada nodo se agrega
la línea `<IP del servidor> servidor-central.local` a `/etc/hosts`; el certificado
del servidor debe incluir ese nombre o esa IP.

## Versión descartada: Guía de Integración y `api.py` del Equipo 3 (4 dic, tarde)

Después de la respuesta, el Equipo 3 compartió una «Guía de Integración — API
del Servidor Central» y un `server/api.py` (FastAPI, aún no está en su
repositorio) que describen **otra** API:

| | Respuesta al contrato | Guía + `api.py` |
|---|---|---|
| Red | HTTPS 8443, `servidor-central.local` | HTTP 8000 en VLAN 10; nodos en VLAN 20, app en VLAN 30 |
| Nodos | `POST /api/v1/access-requests` | `POST /access/node` `{door, identifier, accessMethod}` → `{door, result}` |
| Eventos sin conexión | `POST /api/v1/events/sync` | **no hay ruta** (`synchronize_events()` existe pero no se publica) |
| Salud | `GET /api/v1/health` | no hay (el nodo usa `/openapi.json` de FastAPI) |
| Autenticación del nodo | token + mTLS, puerta ligada a la credencial | ninguna |
| `requestId` / `userId` | sí | no |
| App | (pendiente) | `POST /auth/login {identifier}` y `POST /access/mobile {sessionToken, door}` |

**El nodo funciona con las dos:** `[servidor] api = "contrato"` o `api = "guia"`.
Con `guia`, el nodo decide con `/access/node`, funciona igual sin conexión y
conserva los eventos en su bandeja (no se pierden) hasta que exista una ruta para
enviarlos. El servidor simulado implementa también las rutas de la guía.

Lo que la guía dejaba sin resolver (por eso se eligió el contrato):

1. **¿Cuál de los dos documentos vale?** Se contradicen en puerto, protocolo, rutas
   y autenticación.
2. **No hay forma de enviar los eventos sin conexión** ni los resultados
   físicos de la puerta. Eso contradice su propio BPMN de sincronización y el
   criterio del Equipo 3 en la guía del proyecto («recibir eventos tras pérdida de
   conexión sin duplicados»). Basta con publicar `synchronize_events()` en una ruta.
3. **HTTP sin cifrar y sin autenticación:** cualquier equipo de las VLAN 20 o 30
   puede registrar intentos falsos en la bitácora, y con `/auth/login` obtener una
   sesión para cualquier identificador. Además, las
   credenciales viajan legibles por la red.
4. **Sin `requestId`,** un reintento del nodo duplica la fila y el acuerdo de
   «respuesta tardía» deja de aplicar.
5. **La app sigue sin abrir puertas:** la guía dice que el servidor «no le manda
   ninguna otra instrucción» al nodo, así que un «authorized» en `/access/mobile`
   no mueve ninguna puerta.
6. Los identificadores del ejemplo («user-123») deben ser los mismos que usan los
   nodos («1111»…). Si no coinciden, todo será «not recognized».

## Observaciones del Equipo 2 sobre el código nuevo (ramas del 4 dic, 14:21–14:28)

Su documento dice que CSIM-8 y CSIM-9 estaban vacías, pero ya tienen código
(`server/mobile_access.py`, `server/sessions.py`), además de
`server/node_requests.py` en CSIM-10.

1. **`userId` en la respuesta.** `receive_node_request()` devuelve
   `{"door", "result"}`. Pedimos agregar `"userId"` (y `"requestId"`). El nodo lo
   guarda para llenar `userId` en los eventos que decide sin conexión; sin él,
   esos eventos llegan con `userId: null` y la bitácora pierde al usuario.
2. **Falla de MySQL responde `200 "system error"`.** El nodo lo toma como
   decisión final y no abre, ni siquiera con su copia local. Si prefieren que el
   nodo aplique su política sin conexión (la puerta exterior sigue operando con
   caché y la interior no abre), respondan `503`. Las dos opciones son seguras;
   solo hay que elegir una.
3. **La app no abre ninguna puerta todavía.** `request_mobile_access()` le devuelve
   el resultado a la app, pero nadie avisa al nodo, así que con «authorized» la
   puerta no se mueve. Hace falta el punto 5 (long-poll) o que la app hable con el
   nodo.
4. **`sign_in(identifier)` crea una sesión sin pedir ninguna credencial.** Cualquier
   equipo en la red que conozca un identificador («1111») obtiene una sesión y
   puede pedir acceso. La verificación del teléfono no dice al servidor quién es
   el usuario. Hace falta una credencial verificable: la clave con Argon2 que ya
   usa la API del prototipo, o el vínculo dispositivo-usuario del prototipo
   (LAC-123). Conviene coordinarlo con el Equipo 4.
5. **CSIM-10 genera `uuid4()`.** Ya lo tienen en su lista de correcciones (#3).
   El nodo envía `requestId` en cada solicitud.

Se tomó como base el código del Equipo 3 en
`Gowrgie/CentralServerInformationManagement` (ramas CSIM-11 a CSIM-17, 2 dic 2026):

| Del Equipo 3 | Cómo lo usa el nodo |
|---|---|
| Códigos de puerta `EXTERIOR`, `INTERIOR` | Campo `door` de todas las solicitudes |
| `authorize()` / `process_access_request()` | `POST /api/v1/access-requests` |
| Resultados `authorized`, `no permission`, `not recognized`, `system error` | Campo `result` de la respuesta |
| Métodos usados en sus demos: `buttons`, `GUI`, `facial`, `mobile` | Campo `accessMethod` |
| `synchronize_events(events)` (lotes de 1 a 100, `eventId`, `occurredAt` UTC con `Z`) | `POST /api/v1/events/sync`, mismo formato y misma respuesta |

## Seguridad

- **HTTPS** obligatorio fuera del laboratorio (`https://servidor-central.local:8443`).
  El nodo verifica el certificado con la CA configurada en `[servidor].ca`.
- **Identidad del nodo:** `Authorization: Bearer <token del nodo>` y la
  cabecera `X-Node-Id`. Se recomienda TLS mutuo (`certificado_cliente` y
  `clave_cliente` ya están soportados en el nodo).
- El servidor **no recibe claves ni rostros**. La identidad se verifica en el
  nodo y se envía el `identifier` del usuario ya verificado (o `null` si no se
  reconoció). Esto respeta la nota de `authorize()`: *"Never pass a
  client-claimed ID"*: el servidor solo debe aceptar `identifier` de nodos
  autenticados.

## 1. Salud

`GET /api/v1/health` → `200 {"status": "ok"}`

El nodo lo usa como latido cuando no tiene nada que enviar.

## 2. Solicitud de acceso (en línea)

`POST /api/v1/access-requests`

```json
{
  "requestId": "6f1c2a9e-4b7d-4c1e-9a53-0d2e8b7f4a10",
  "nodeId": "nodo-exterior",
  "door": "EXTERIOR",
  "accessMethod": "buttons",
  "identifier": "1111"
}
```

Respuesta `200`:

```json
{"requestId": "6f1c2a9e-...", "result": "authorized", "userId": 1}
```

- El servidor **decide y registra** el intento (como `process_access_request`).
  Se sugiere usar `requestId` como `event_id`, así un reintento del nodo no
  duplica la fila.
- `userId` es el id central del usuario (o `null`). El nodo lo guarda para
  poder llenar `userId` en los eventos que sincroniza después.
- Usuario desconocido o `identifier: null` → `"not recognized"`.
  Usuario inactivo → `"no permission"`.
- **Tiempo:** el nodo espera como máximo `tiempo_espera_s` (2 s). Si no hay
  respuesta, decide sin conexión y después manda el intento por la
  sincronización.
- `4xx`: datos inválidos (el nodo no reintenta, no abre y guarda el intento en la
  bandeja con `result: "system error"`). `5xx` o sin respuesta: se trata como
  sin conexión.

## 3. Sincronización de eventos

`POST /api/v1/events/sync` con el formato exacto de `synchronize_events()`:

```json
{
  "events": [
    {
      "eventId": "b2a4c0de-1f2e-4c3b-9a8d-7e6f5a4b3c2d",
      "userId": 1,
      "door": "EXTERIOR",
      "occurredAt": "2026-12-04T18:31:07.412Z",
      "accessMethod": "buttons",
      "result": "authorized"
    }
  ]
}
```

Respuesta `200` (la de `synchronize_events()`):

```json
{"confirmed": ["b2a4c0de-..."], "failed": [{"eventId": "...", "code": "EVENT_ID_CONFLICT"}]}
```

`400` si el lote es inválido (`InvalidBatch`). El nodo entonces reenvía uno por
uno y aparta solo el evento malo.

El nodo envía dos tipos de evento:

| Evento | `result` |
|---|---|
| Decisión tomada **sin conexión** | `authorized`, `no permission`, `not recognized`, `system error` |
| Rechazo decidido en el nodo (rol equivocado en la pantalla) | `no permission` |
| **Resultado físico** de la puerta tras autorizar (BPMN del Equipo 3), según el Equipo 1 | `door opened`, `interlock blocked`, `opening failed`, `no presence` |

Reglas del nodo:

- Borra un evento de su bandeja **solo** cuando su `eventId` viene en `confirmed`.
- `EVENT_ID_CONFLICT`, `UNKNOWN_USER`, `UNKNOWN_DOOR`: se apartan en
  `eventos_rechazados` para revisión (no se reintentan).
- Cualquier otro fallo o la falta de respuesta: se reintenta con espera creciente
  (10 s, 20 s, 40 s… hasta 60 s, con algo de azar).

## 4. Órdenes del servidor para la app

El BPMN del Equipo 3 dice que, al autorizar una solicitud de la app, el servidor
*"notifica al nodo de la puerta"*. Se hace con espera larga (el nodo inicia la
conexión, así no hay que abrir puertos de entrada en la Raspberry). Flujo
completo: la app hace `POST /access/mobile {sessionToken, door, requestId}`; si el
servidor autoriza, deja una orden para el nodo de esa puerta; la app consulta
`GET /access/mobile/{requestId}` hasta ver el resultado físico.

`GET /api/v1/nodes/{nodeId}/commands?wait=20` → espera hasta 20 s (el Equipo 3
acepta hasta 25) y responde

```json
{"commands": [{"commandId": "…", "type": "open", "door": "EXTERIOR",
               "requestId": "…", "identifier": "1111", "userId": 1}]}
```

`POST /api/v1/nodes/{nodeId}/commands/{commandId}/ack` con
`{"outcome": "door opened" | "interlock blocked" | "opening failed" | "no presence"}`
(otro valor = 400; `commandId` desconocido o ya confirmado = 404).

- El servidor guarda el `outcome` en la **misma fila** de esa solicitud
  (`event_id = requestId`), así la app lo ve de inmediato (pedido 2.2 del Equipo 4).
- Por eso el nodo **no** manda además un evento por `/events/sync` para una orden;
  solo lo hace si el ack falla (servidor caído, 404…), para no perder el resultado.
- El nodo solo abre si el PIR detectó a alguien en los últimos segundos; si está
  atendiendo otro intento, la orden espera a que termine, pero si esperó más de 25 s
  no se ejecuta y se confirma como `opening failed` (el Equipo 3 la vence a los 30 s).
  Si la orden es para otra puerta, selecciona esa puerta. Se activa con
  `[comandos] habilitado = true`.
- Traducción de la capa del Equipo 1: `ABIERTO`/`YA_ABIERTA` → `door opened`;
  `BLOQUEADO_INTERBLOQUEO` → `interlock blocked`; `BLOQUEADO_ALARMA` → `alarm active`;
  `BLOQUEADO_SIN_PRESENCIA` → `no presence`; `FALLA` → `opening failed`.

## 5. Presencia por puerta (para la app)

`POST /api/v1/nodes/{nodeId}/presence` con `{"door": "EXTERIOR", "present": true}`.
El token debe ser el de esa puerta (403 si no). El servidor da por vencido un
reporte a los **5 s** (falla cerrado: sin reporte reciente, «no hay presencia»), y la
app consulta `GET /presence?door=EXTERIOR` antes de dejar pedir acceso (criterio
C3 del Equipo 4).

- Cada nodo reporta cada `intervalo_s` (2 s) y **en cuanto cambia** el PIR.
- El valor es el mismo que la presencia que habilita la interacción en el nodo (PIR
  con su ventana de 10 s desde el 7 dic). **Con una sola Raspberry y un solo PIR, las dos puertas
  reportan el mismo valor.**
- Mientras el PIR se estabiliza (30 s al arrancar) no se reporta nada.
- Se configura en `[presencia]` (`reportar`, `intervalo_s`).

## 6. Fuera de la API: usuarios del panel en `central_server` (7 dic, por acordar)

El panel de administración de la pantalla del nodo (`src/gui.py`) escribe **directo en la
base del Equipo 3**, no por HTTP, para que un alta o una baja hecha en la Raspberry también
cuente cuando decide el servidor. Módulo: `src/scripts_db/servidor_central_usuarios.py`.

- Cuenta propia: `control_acceso_central`@`localhost`, creada con
  `CREATE USER` y luego `src/scripts_db/grant_central_sync.sql` (después de sus migraciones 001 a 007; lo corre quien administra el MySQL). Permisos:
  `SELECT, INSERT (role_id, identifier), UPDATE (is_active)` en `users`; `SELECT, INSERT, DELETE` en
  `door_permissions`; `SELECT` en `roles` y `doors`. No toca su bitácora ni sus nodos.
- Reglas, iguales a las de su `server/users.py`: el usuario nuevo lleva rol `USER`; una
  baja es `is_active = 0` y **nunca se borra** (`access_attempts` apunta a él); reactivar
  devuelve las puertas que tenía. Lo único que su código no hace: quitar filas de
  `door_permissions` cuando se desmarca una puerta.
- Su servidor ya respeta `is_active` (`node_requests.py`, `sessions.py`): un usuario dado
  de baja se rechaza también desde la app.
- Variables: `CENTRAL_DB_PASSWORD` (obligatoria), `CENTRAL_DB_HOST` (`127.0.0.1`),
  `CENTRAL_DB_PORT` (`3306`), `CENTRAL_DB_USER`, `CENTRAL_DB_NAME` (`central_server`),
  `CENTRAL_DB_SSL_CA`.
- Riesgo: depende de sus tablas `users`, `door_permissions`, `roles` y `doors`. Si una
  migración suya las cambia, hay que avisarnos.

**Pendiente:** que el Equipo 3 lo acepte, cree la cuenta y diga quién es dueño de las altas
(sus FR-01 y FR-02 dicen que el servidor administra usuarios). Alternativa si no lo aceptan:
rutas de administración en su API (`POST/PATCH /api/v1/users`) y el panel las usaría en vez
del MySQL.

## Pendiente con el Equipo 3 (7 dic)

1. La prueba conjunta: dirección, certificado con esa IP y los dos tokens
   (`scripts/issue_node_token.py nodo-exterior EXTERIOR` y `nodo-interior INTERIOR`).
   Procedimiento completo en `docs/PRUEBA_SERVIDOR_REAL.md`.