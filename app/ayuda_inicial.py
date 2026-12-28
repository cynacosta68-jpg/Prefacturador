"""Preguntas frecuentes iniciales de la Ayuda. Se cargan una sola vez, cuando la tabla está vacía; después se
editan desde «Administrar ayuda». Formato de la respuesta: renglones; los que empiezan con «1. » arman una lista
numerada, los que empiezan con «- » una lista simple, y **así** va la negrita.

Cada entrada: (sección, tema, pregunta, respuesta)."""

PREGUNTAS = [
    # ───────────── Primeros pasos ─────────────
    ("general", "Ingreso", "Es la primera vez que entro. ¿Qué tengo que hacer?", """
El administrador te da un usuario y una contraseña inicial.
1. Ingresá con esos datos.
2. La aplicación te pide cambiar la contraseña antes de seguir.
3. Elegí una de al menos 10 caracteres, con letras y números, que no incluya tu nombre de usuario.
A partir de ahí ves en el menú solo los módulos que tenés habilitados."""),
    ("general", "Ingreso", "Olvidé mi contraseña o mi usuario quedó bloqueado. ¿Cómo sigo?", """
Después de 5 contraseñas incorrectas seguidas el usuario se bloquea 15 minutos y se desbloquea solo.
Si olvidaste la contraseña, o no podés esperar, pedile al administrador que la restablezca: te da una nueva y al entrar la cambiás por la tuya."""),
    ("general", "Ingreso", "Me sale «Sesión vencida». ¿Perdí lo que estaba haciendo?", """
No. La sesión se cierra sola a los 60 minutos sin actividad y, como máximo, a las 12 horas. Volvé a ingresar y seguí: todo lo que ya habías guardado está.
Lo único que se pierde es lo que tenías escrito en un formulario sin guardar."""),
    ("general", "Ingreso", "¿Cómo cambio mi contraseña?", """
En la pantalla de inicio está el botón **Cambiar contraseña**. Te pide la actual y la nueva."""),
    ("general", "Menú", "No veo un módulo que antes veía, o que ve una compañera.", """
Cada usuario ve solo los módulos que el administrador le habilitó. Si necesitás uno que no aparece, pedíselo: lo tilda en Usuarios y lo ves al volver a entrar."""),
    ("general", "Menú", "¿Por qué no debo compartir mi usuario?", """
Todo lo que se hace queda registrado con el usuario, la fecha y la hora. Si prestás tu usuario, lo que haga la otra persona queda a tu nombre. Cada persona tiene que entrar con el suyo y usar **Salir** al terminar."""),
    ("general", "Menú", "¿Cómo adjunto una captura de pantalla sin guardarla primero?", """
En cualquier campo de adjuntos podés pegar la captura directamente:
1. Tomá la captura (en Windows, tecla Windows + Mayús + S).
2. Hacé clic en el formulario y pegá con Ctrl + V.
También podés arrastrar el archivo desde una carpeta hasta el campo."""),

    # ───────────── Pre-facturación ─────────────
    ("prefact", "Recorrido", "¿En qué orden se trabaja un período?", """
1. **Padrón**: que la base de profesionales de la obra social esté al día.
2. **Valores**: subir la grilla del período.
3. **Bot EVWEB**: extraer las prestaciones validadas del rango de fechas.
4. **Pre-facturación**: subir el archivo validado, corregir y procesar.
5. **Facturación**: revisar, rechazar lo que esté mal y generar el template.
6. **Templates**: descargar el template.
7. **Presentaciones**: convertir al formato de la obra social y presentar en su portal.
Padrón y Valores se hacen una vez por período; el resto se repite las veces que haga falta."""),
    ("prefact", "Recorrido", "¿Cómo se escribe el período?", """
Siempre con seis dígitos, mes y año juntos, sin barras ni espacios: octubre de 2026 es **102026**. Si lo escribís de otra forma aparece «El período debe tener formato MMAAAA»."""),
    ("prefact", "Recorrido", "¿Cómo sé en qué obra social estoy trabajando?", """
El nombre figura en la segunda fila de la pantalla, al lado del botón Volver. Todo lo que subas o modifiques afecta solo a esa obra social: miralo antes de subir un archivo."""),
    ("prefact", "Padrón y valores", "Subí un archivo y dice «El archivo no parece una grilla de valores».", """
En Valores va el Excel de la grilla tal como lo entrega la obra social. Ese aviso sale cuando se sube otro archivo, por ejemplo el padrón. No se modificó nada: subí la grilla en Valores y el padrón en Padrón."""),
    ("prefact", "Padrón y valores", "Importar el padrón, ¿borra lo que cargué a mano?", """
Sí. «Importar base» reemplaza todo el padrón de esa obra social por el contenido del archivo. Para un cambio puntual usá **Editar** o **+ Agregar**. Antes de importar conviene bajar el padrón actual con **Exportar Excel**."""),
    ("prefact", "Bot EVWEB", "El bot dice «Login fallido».", """
El usuario o la contraseña de EVWEB que escribiste no son correctos. Verificá entrando a EVWEB a mano con esos mismos datos y volvé a intentar."""),
    ("prefact", "Bot EVWEB", "El bot dice «Ya hay una extracción en curso».", """
Otra persona está usando el bot en ese momento. Se hace una extracción por vez: esperá a que termine y volvé a iniciarla."""),
    ("prefact", "Bot EVWEB", "El bot terminó «sin registros». ¿Está mal?", """
No necesariamente: significa que en ese rango de fechas EVWEB no tenía prestaciones aprobadas y sin facturar. Revisá que el rango de fechas de carga sea el correcto."""),
    ("prefact", "Pre-facturación", "Todas las líneas salen «SIN EVWEB».", """
Falta la extracción de EVWEB de esas fechas, o ya fue archivada. Hacé la extracción con el Bot EVWEB para el rango que corresponde y volvé a subir el archivo validado."""),
    ("prefact", "Pre-facturación", "Hay líneas «SIN PADRON». ¿Qué hago?", """
El profesional no está en el padrón de esa obra social. Tenés dos caminos:
- Agregarlo en **Padrón** con su cuenta, categoría y matrícula.
- Corregir la cuenta directamente en la línea con **Modificar**."""),
    ("prefact", "Pre-facturación", "Subí un archivo y me avisa que hay filas repetidas.", """
El archivo trae transacciones que ya están cargadas. La importación se frena y no se importa nada, para no duplicar. El cuadro indica cuántas son y dónde están. Si corresponde, eliminá las anteriores o subí solo lo nuevo."""),
    ("prefact", "Pre-facturación", "No me deja procesar una línea.", """
Le falta algún dato obligatorio: cuenta, profesional, código o valor. Abrila con **Modificar**, completá lo que indica el aviso y volvé a procesar."""),
    ("prefact", "Pre-facturación", "Si corrijo la cuenta en una línea, ¿cambia el padrón?", """
No. Lo que modificás en una línea vale solo para esa línea: no cambia el padrón ni las demás líneas del mismo profesional. Si el dato está mal en el padrón, corregilo también ahí."""),
    ("prefact", "Facturación y templates", "Una línea no debía facturarse todavía. ¿Cómo la saco?", """
En Facturación usá **Rechazar**: la línea vuelve a Pre-facturación. No se pierde; queda ahí para corregirla y procesarla de nuevo."""),
    ("prefact", "Facturación y templates", "El template salió mal. ¿Se puede deshacer?", """
Sí, con **Deshacer** en Templates: lo elimina y devuelve todas sus líneas a Facturación para corregirlas y generar otro. Hacelo antes de importar el template en EVWEB.
Si aparece «Las líneas de este template ya fueron archivadas», pasó el día 25 y ya no se puede: consultá al administrador."""),
    ("prefact", "Facturación y templates", "No encuentro datos de meses anteriores.", """
El día 25 de cada mes la aplicación archiva el período ya presentado y lo quita de las pantallas de trabajo. No se borró: el administrador lo descarga desde Archivo."""),

    # ───────────── S.E.R.O.S. ─────────────
    ("seros", "Ingreso", "¿Cómo entro a S.E.R.O.S.? ¿Tiene otro usuario?", """
Se entra desde **Pre-facturación**, con la tarjeta S.E.R.O.S., usando el mismo usuario del Prefacturador: no tiene contraseña propia. Para volver, «Volver al Prefacturador»."""),
    ("seros", "Recorrido", "¿Cuál es el circuito de trabajo?", """
1. **Usuarios**: la base de profesionales con sus accesos de Conexia.
2. **Facturación**: «Iniciar Ambulatorio» o «Iniciar Prácticas» descarga los reportes del período.
3. **Administración de prácticas**: analizar, revisar, corregir y aprobar.
4. **Facturación a emitir**: preparar el template y aceptarlo.
5. **Repositorios**: descargar PDF y templates.
La pantalla Inicio resalta el paso que sigue."""),
    ("seros", "Descarga", "Inicié la descarga dos veces para el mismo período. ¿Se duplica?", """
No. Volver a iniciar el mismo tipo y período retoma lo que faltaba; por defecto no vuelve a bajar lo que ya está. Para bajar todo de nuevo hay que tildar «Volver a descargar lo que ya se bajó en este período»."""),
    ("seros", "Descarga", "La descarga quedó en pausa sola.", """
El bot se pausa cuando encuentra varios errores seguidos o llega al tope de ingresos por hora, para no bloquear la conexión con Conexia. En Facturación se ve el motivo; se reanuda con «Reanudar» y, si quedaron errores, con «Reintentar errores»."""),
    ("seros", "Descarga", "Tengo un reporte bajado a mano. ¿Lo puedo cargar?", """
Sí. En Administración de prácticas, **Subir PDF a mano**. El tipo (Ambulatorio o Prácticas) lo define el encabezado del propio reporte, así que no importa desde qué solapa lo subas. Si el mismo PDF ya estaba, no se guarda dos veces."""),
    ("seros", "Control de totales", "Un reporte figura «con diferencias». ¿Qué significa?", """
La suma de las prácticas listadas no coincide con el resumen por código o el Total General del propio reporte. Con **Ver detalle** se ve qué código y qué concepto no coincide y por cuánto.
Si el PDF vino con importes cortados, **Ajustar al importe unitario** lleva cada práctica a su valor correcto. Mientras haya diferencias, la vista previa del template no deja aceptar."""),
    ("seros", "Control de totales", "¿Para qué sirve «Revisar información cargada»?", """
Vuelve a leer todos los reportes del período con el lector y los controles actuales: corrige importes mal leídos, agrega líneas que falten y repite el control. No toca las prácticas ya emitidas ni las eliminadas, y cada cambio queda como versión."""),
    ("seros", "Prácticas", "Una práctica dice «sin cuenta» y no entra al template.", """
El profesional no tiene cargada la cuenta. Se completa desde la tabla, con el lápiz de la columna Cuenta: vale para todas sus prácticas y para los templates que se preparen desde ese momento."""),
    ("seros", "Prácticas", "Modifiqué o eliminé una práctica por error.", """
Cada práctica guarda sus versiones. El número de la columna de versión abre el historial y permite **restaurar** una anterior. Las eliminadas se ven tildando «Ver eliminadas»."""),
    ("seros", "Template", "Emití un template y me equivoqué.", """
En Repositorios, **DESHACER** sobre ese template: las prácticas vuelven a «Facturación a emitir» para corregirlas y preparar otro. Queda registrado en Historial."""),

    # ───────────── Atención al socio ─────────────
    ("atencion", "Tickets", "¿Qué diferencia hay entre una consulta y un reclamo?", """
La consulta es un pedido de información o de una gestión. El reclamo expresa una disconformidad con algo que ya ocurrió. Al cargar, la «i» al lado de cada botón lo recuerda. En los gráficos las consultas van en gris y los reclamos en rojo oscuro."""),
    ("atencion", "Tickets", "¿Cómo cargo una consulta o un reclamo?", """
1. En **Consultas y reclamos**, «+ Nueva consulta» o «+ Nuevo reclamo».
2. Escribí la cuenta o el apellido del profesional y elegilo de la lista.
3. Elegí obra social (o «No aplica»), origen y categoría. El referente y el área se completan solos.
4. Guardá. El sistema pone el número, la fecha y el estatus Abierto."""),
    ("atencion", "Tickets", "Cargué un ticket y me dice que ya existía uno.", """
Si ese profesional ya tenía un ticket abierto por el mismo tema, no se crea otro: se suma un contacto al existente y te avisa. Seguí trabajando sobre ese ticket."""),
    ("atencion", "Tickets", "Lo resolví en el momento. ¿Tengo que dejarlo abierto?", """
No. Si el origen es **Presencial** o **Celular**, el formulario permite finalizarlo al cargarlo: escribís la respuesta y queda cerrado en el mismo paso."""),
    ("atencion", "Tickets", "¿Cómo derivo un ticket a otra área?", """
Abrí el ticket y usá **Derivar**. Elegís el área y, si querés, una persona: a ella le llega un mail con los datos y el botón «Responder aquí», con copia a su jefe o coordinador. Lo que responda queda en el ticket como novedad."""),
    ("atencion", "Tickets", "¿Qué son las «Novedades»?", """
Son las respuestas que escribió la persona a la que derivaste el ticket. Aparecen en el Panel como «Novedades sobre su consulta N° …». Al hacer clic se abre el ticket y la novedad se da por vista."""),
    ("atencion", "Tickets", "¿Cómo cierro un ticket?", """
Con **Finalizar ticket**: escribís la respuesta, adjuntás la evidencia y marcás que el interesado confirmó la recepción. El profesional recibe un mail con la respuesta y una encuesta del 1 al 5.
Un ticket cerrado ya no se puede modificar."""),
    ("atencion", "Plazos", "¿Cuándo vence un ticket?", """
Los plazos se cuentan en días hábiles. Al día sin cerrarse figura «Por vencer» y sale un mail de alerta; a los dos días figura «Vencido»."""),
    ("atencion", "Padrón", "Al profesional no le llegó el mail de cierre.", """
Lo más común es que no tenga un mail válido en el Padrón de profesionales. En esa pestaña, el filtro «Solo sin mail válido» muestra a quiénes les falta. Cargalo con el lápiz y el próximo aviso le llega."""),
    ("atencion", "Otras gestiones", "No me deja finalizar un aviso o registrar el retiro de una devolución.", """
Falta la notificación al profesional, que es obligatoria. Usá el botón **Notificar** de esa fila; si dice «No salió», revisá el mail y volvé a notificar. Con la notificación enviada se habilita el cierre."""),
    ("atencion", "Otras gestiones", "¿Para qué sirven «Novedades de obras sociales» y «Otros» en los avisos?", """
«Novedades de obras sociales» registra una comunicación de una obra social que hay que transmitir. «Otros» es para lo que no entra en los demás tipos. En los dos, la obra social y el profesional son opcionales."""),
    ("atencion", "Permisos", "Veo todo pero no puedo cargar ni modificar.", """
Tu usuario tiene Atención al socio en modo consulta. La gestión la hacen el operador de Atención al socio, el operador administrador y el administrador. Si te corresponde gestionar, pedile al administrador que cambie tu rol."""),

    # ───────────── Facturación a profesionales ─────────────
    ("factprof", "Recorrido", "¿Cuál es el circuito?", """
1. **Relevar**: traer las facturas de la obra social y su composición por profesional.
2. **Solicitar**: pedirle a cada profesional su factura individual por mail.
3. **Confeccionada**: el profesional (o el analista) adjunta el comprobante.
4. **Presentar**: subir al portal (MEDIFE) o enviar a la obra social (SWISS MEDICAL, OSDE, SEROS)."""),
    ("factprof", "Relevar", "¿El relevamiento se hace solo?", """
En MEDIFE, SWISS MEDICAL y OSDE, si el administrador guardó un usuario de EVWEB en Configuración, se actualiza solo todos los días con las facturas del mes. **SEROS se releva únicamente a mano**, con «Iniciar relevamiento»."""),
    ("factprof", "Relevar", "Me avisa que la suma de la composición no coincide con el total.", """
La suma de los importes por profesional no da el total de la factura. Revisá la composición con doble clic: puede faltar un profesional o haber un importe mal copiado si se cargó a mano."""),
    ("factprof", "Relevar", "Eliminé una factura y no vuelve a aparecer al relevar.", """
Es a propósito: lo que eliminás no se vuelve a traer. Si fue un error, se revierte debajo de la lista, en las eliminadas."""),
    ("factprof", "Solicitar", "A un profesional no le puedo solicitar la factura.", """
No tiene mail en el Padrón de profesionales. Cargáselo ahí, o adjuntá vos la factura desde la fila."""),
    ("factprof", "Solicitar", "El profesional no respondió.", """
Tiene 2 días hábiles. Pasado ese plazo la fila se marca «Sin respuesta» y se puede volver a solicitar."""),
    ("factprof", "Comprobantes", "Adjunté la factura y no leyó el número ni el punto de venta.", """
La lectura automática funciona con PDF con texto. Si es una imagen o un PDF escaneado, completá los datos con **Cargar datos**; con **Corregir datos** se ajusta lo que haya leído mal."""),
    ("factprof", "Presentar", "¿Qué recibe la obra social cuando envío la presentación?", """
Un mail con el período, el código de presentación y el botón «Ver y descargar comprobantes». Ese enlace muestra solo los comprobantes de esa presentación y vale 60 días."""),
    ("factprof", "Notas de crédito", "MEDIFE aplicó un débito. ¿Cómo lo gestiono?", """
1. En la composición de la factura, tildá las filas y usá **Analizar débitos**.
2. En «Notas de crédito», **Gestionar**: cargá importe y motivo e indicá si corresponde.
3. Si no corresponde, **Reclamar** le escribe a MEDIFE. Si corresponde, **Solicitar NC** se la pide al profesional.
4. Con la nota de crédito adjunta se presenta en el portal y se marca **Enviada**."""),

    # ───────────── Seguimiento de tareas ─────────────
    ("tareas", "Mis tareas", "¿Dónde veo las tareas que me asignaron?", """
En **Seguimiento de tareas → Mis tareas**. Están en el orden de prioridad que fijó tu jefe o coordinador: empezá por la primera. Con «Gestionar» abrís cada una."""),
    ("tareas", "Mis tareas", "¿Cómo marco que terminé una tarea?", """
Abrila con «Gestionar» y usá **Finalizar tarea**. Sale de Mis tareas y pasa a **Finalizadas**, con toda su trazabilidad.
En las de facturación mensual se avanza paso por paso con «Registrar avance»; el último paso la finaliza."""),
    ("tareas", "Mis tareas", "¿Cuándo se considera terminada una facturación mensual?", """
Cuando la presentación quedó hecha en el portal de la obra social, no cuando se emitió la factura. Por eso el último paso es el de la presentación."""),
    ("tareas", "Vencimientos", "¿Qué significan el reloj, el triángulo, la campana y el rayo?", """
- Reloj verde: en plazo.
- Triángulo: faltan dos días hábiles o menos.
- Campana roja: venció.
- Rayo: la tarea es urgente, independientemente del vencimiento."""),
    ("tareas", "Vencimientos", "¿Cómo se cuentan los días y las estrellas?", """
El tiempo corre desde que te la asignan hasta que la finalizás, en días hábiles (sin sábados, domingos ni feriados). Las estrellas dependen de cuándo la terminaste respecto del tope:
- 5: antes del tope.
- 4: el día del tope.
- 3: hasta un día hábil de demora.
- 2: hasta tres días.
- 1: más de tres días."""),
    ("tareas", "Prórrogas y reasignaciones", "No voy a llegar antes del tope. ¿Qué hago?", """
Pedí una prórroga antes de que venza:
1. Abrí la tarea con «Gestionar».
2. Tocá **Solicitar prórroga**, indicá la nueva fecha y el motivo.
3. Tu jefe o coordinador la acepta o la rechaza. Mientras tanto la tarea muestra que la solicitud está esperando respuesta.
Si la acepta, el tope se actualiza. Si la rechaza, sigue valiendo el original. Solo puede haber una solicitud pendiente por tarea."""),
    ("tareas", "Prórrogas y reasignaciones", "Me asignaron una tarea que debería hacer otra persona.", """
Abrila y usá **Solicitar reasignación**, con el motivo. Si tu jefe o coordinador la acepta, la tarea se cierra para vos y se crea para la otra persona con la trazabilidad que ya tenía."""),
    ("tareas", "Prórrogas y reasignaciones", "Soy coordinadora y no veo una solicitud que pedí yo.", """
Es a propósito: nadie ve ni responde sus propias solicitudes. Las responde tu superior o el administrador."""),
    ("tareas", "Asignar (jefes)", "¿Cómo asigno una tarea y fijo su prioridad?", """
1. En **Gestión del equipo**, «Asignar tarea».
2. Completá título, persona y tope. Podés marcarla urgente y elegir si la ve todo el equipo o solo quien la recibe.
3. Tildá «Establecer la prioridad» para ordenarla frente a sus otras tareas, o usá después el botón **Prioridades** de esa persona.
En la pantalla de prioridades se arrastra cada tarea a su lugar. Si el orden cambia, a la colaboradora le llega un aviso por mail."""),
    ("tareas", "Asignar (jefes)", "No puedo asignarle una tarea a alguien de otra área.", """
Cada jefe o coordinador asigna dentro de su área. Si tenés más de un área a cargo, el administrador las agrega en Configuración, en «Otras áreas a cargo»."""),
    ("tareas", "Avisos por mail", "No me llegan los avisos por mail.", """
Revisá, en este orden:
1. La carpeta de correo no deseado.
2. Que tu mail esté bien cargado en tu usuario: lo corrige el administrador en Usuarios.
Los avisos son tres: tarea nueva, tareas por vencer (dos días hábiles antes) y cambio de prioridad."""),

    # ───────────── Portal de presentación ─────────────
    ("portal", "Uso", "¿Para qué sirve el Portal de presentación?", """
Reúne, por cada obra social, los contactos, el portal donde se presenta, la modalidad de presentación, el plazo y los referentes. Es el lugar para consultar cómo y dónde se presenta cada una."""),
    ("portal", "Uso", "¿Cómo encuentro los datos de una obra social?", """
Usá **Buscar** con parte del nombre. En la fila se ven la modalidad de presentación, el plazo, los referentes, los mails y el teléfono. Con **Presentar** se inicia la presentación de esa obra social."""),
    ("portal", "Uso", "Cambió un contacto o el referente de una obra social.", """
Se modifica con **Cambiar**, en la fila de esa obra social. El referente principal y el suplente que figuran acá son los que usa Seguimiento de tareas para asignar las facturaciones mensuales, así que conviene tenerlos al día."""),
    ("portal", "Uso", "¿Se ven las contraseñas de los portales?", """
No se muestran en los listados ni se exportan. Quedan guardadas cifradas y solo se usan para ingresar al portal."""),

    # ───────────── Administración ─────────────
    ("admin", "Usuarios", "¿Cómo creo un usuario y qué rol le pongo?", """
En **Usuarios** se crea el usuario nuevo. Los roles:
- **Administrador**: todo, incluida la administración.
- **Operador administrador**: gestiona los módulos que tenga tildados y asigna tareas en su área; no entra a usuarios, auditoría ni copias.
- **Operador**: trabaja la facturación; en Atención al socio solo consulta.
- **Operador de Atención al socio**: gestiona Atención al socio y tareas.
Después tildá los módulos que va a ver."""),
    ("admin", "Usuarios", "Un usuario olvidó la contraseña.", """
En Usuarios, restablecé la contraseña desde su fila. Le das la nueva y al entrar la aplicación lo obliga a cambiarla."""),
    ("admin", "Usuarios", "No me deja eliminar un usuario.", """
No se puede eliminar al propio usuario ni a uno que tenga tareas en curso. Reasigná o anulá sus tareas en Seguimiento de tareas y volvé a intentar."""),
    ("admin", "Usuarios", "En el esquema mensual de tareas aparece «Sin usuario».", """
La referente de esa obra social todavía no tiene un usuario vinculado. Creá su usuario y, en Seguimiento de tareas → Configuración, vinculalo con su persona. A partir de ahí se le asignan solas sus tareas mensuales."""),
    ("admin", "Resguardo", "¿Dónde veo quién hizo cada cosa?", """
En **Auditoría**: cada acción con usuario, fecha, hora y detalle. Se puede filtrar y exportar."""),
    ("admin", "Resguardo", "¿Las copias de seguridad incluyen los videos de Ayuda?", """
No. La copia diaria guarda la base de datos; los videos quedan fuera para que no crezca. Conservá los originales de los videos fuera del servidor."""),
    ("admin", "Ayuda", "¿Cómo agrego un video o una pregunta frecuente?", """
En Ayuda → **Administrar ayuda**:
- **Videos**: «Subir video», en formato MP4. Conviene grabarlos en 1280×720 para que pesen poco.
- **Preguntas frecuentes**: «Nueva pregunta», con su sección y tema.
- **Consultas**: al responder una, podés publicarla como pregunta frecuente."""),
]
