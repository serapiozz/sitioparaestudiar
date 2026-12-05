from flask import Flask, render_template, redirect, url_for, request, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from flask_bcrypt import Bcrypt
import os
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta
from flask_migrate import Migrate
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timezone

# --- PLANTILLA POR DEFECTO PARA CURSOS ---
DEFAULT_COURSE_TEMPLATE = """
<h1>Apuntes de Clase</h1>
<p>Escribe aquí tus notas, resúmenes y desarrollos...</p>
"""

app = Flask(__name__)

# --- Configuración ---
basedir = os.path.abspath(os.path.dirname(__file__))
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(basedir, 'instance', 'database.db')
app.config['SECRET_KEY'] = 'una_llave_secreta_muy_dificil'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'static/profile_pics'
app.config['ALLOWED_EXTENSIONS'] = {'png', 'jpg', 'jpeg', 'gif'}

db = SQLAlchemy(app)
migrate = Migrate(app, db, render_as_batch=True)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

# --- TABLAS DE RELACIÓN ---
friends_table = db.Table('friends',
                         db.Column('user_id', db.Integer, db.ForeignKey('user.id'), primary_key=True),
                         db.Column('friend_id', db.Integer, db.ForeignKey('user.id'), primary_key=True)
                         )


# --- MODELO DE SOLICITUD DE AMISTAD (NUEVO) ---
class FriendRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    receiver_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

    # Relaciones para saber quién la mandó y quién la recibe
    sender = db.relationship('User', foreign_keys=[sender_id], backref='sent_requests')
    receiver = db.relationship('User', foreign_keys=[receiver_id], backref='received_requests')


# --- MODELO DE USUARIO ---
class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(20), nullable=False, unique=True)
    password = db.Column(db.String(80), nullable=False)

    # Perfil
    university = db.Column(db.String(100), nullable=True)
    profile_pic = db.Column(db.String(120), nullable=False, default='default.jpg')
    bio = db.Column(db.String(500), nullable=True)

    # --- NUEVOS CAMPOS ---
    name = db.Column(db.String(100), nullable=True)  # Nombre real (Ej. Sergio)
    gender = db.Column(db.String(20), nullable=True)  # M, F, Otro

    # Redes
    spotify = db.Column(db.String(200), nullable=True)
    instagram = db.Column(db.String(200), nullable=True)

    settings_focus_minutes = db.Column(db.Integer, default=25)
    is_setup_complete = db.Column(db.Boolean, default=False)

    # Estado en vivo
    last_seen = db.Column(db.DateTime, default=datetime.utcnow)
    current_activity = db.Column(db.String(100), nullable=True)

    courses = db.relationship('Course', backref='student', lazy=True)

    # Relación de Amistad (Simétrica)
    friends = db.relationship('User',
                              secondary=friends_table,
                              primaryjoin=(friends_table.c.user_id == id),
                              secondaryjoin=(friends_table.c.friend_id == id),
                              backref=db.backref('friended_by', lazy='dynamic'),
                              lazy='dynamic')

    def add_friend(self, user):
        if not self.is_friend(user):
            self.friends.append(user)
            user.friends.append(self)

    def is_friend(self, user):
        return self.friends.filter(friends_table.c.friend_id == user.id).count() > 0

    # --- NUEVOS MÉTODOS AUXILIARES PARA SOLICITUDES ---
    def has_pending_request_from(self, user_id):
        return FriendRequest.query.filter_by(
            sender_id=user_id,
            receiver_id=self.id
        ).first() is not None

    def has_sent_request_to(self, user_id):
        return FriendRequest.query.filter_by(
            sender_id=self.id,
            receiver_id=user_id
        ).first() is not None

    def total_hours(self):
        total_mins = sum(c.total_minutes for c in self.courses)
        return round(total_mins / 60, 1)

    def is_online(self):
        if self.last_seen:
            # Reducimos a 90 segundos para mayor precisión
            return datetime.utcnow() - self.last_seen < timedelta(seconds=90)
        return False


class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    total_minutes = db.Column(db.Integer, default=0)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    notes = db.Column(db.Text, nullable=True)

    # NUEVO: Fecha de actualización para ordenar las tarjetas
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)

    links = db.relationship('CourseLink', backref='course', lazy=True, cascade="all, delete-orphan")
    #sessions = db.relationship('StudySession', backref='course', lazy=True)

# --- NUEVO MODELO: HISTORIAL DE SESIONES ---
class StudySession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=True) # Opcional por si borras el curso
    minutes = db.Column(db.Integer, nullable=False)
    date = db.Column(db.DateTime, default=datetime.utcnow) # Guarda fecha Y hora exacta

    # Relaciones
    student = db.relationship('User', backref=db.backref('sessions', lazy=True))
    course = db.relationship('Course', backref=db.backref('sessions', lazy=True))

# --- NUEVO MODELO: ENLACES DEL CURSO ---
class CourseLink(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False) # Ej: "Drive de la clase"
    url = db.Column(db.String(500), nullable=False)   # Ej: "https://..."
    category = db.Column(db.String(50), nullable=False, default='Recursos')
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False)
    image_url = db.Column(db.String(500), nullable=True)  # Foto del link
    description = db.Column(db.String(300), nullable=True)  # Pequeña descripción

# --- NUEVA TABLA: Historial de sesiones ---
class StudyLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False)
    minutes = db.Column(db.Integer, nullable=False)
    date = db.Column(db.DateTime, default=datetime.utcnow) # Guarda cuándo ocurrió

    # Relaciones (opcional, ayuda a acceder fácil)
    course = db.relationship('Course', backref='logs')

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


@app.before_request
def before_request():
    if current_user.is_authenticated:
        current_user.last_seen = datetime.now(timezone.utc)
        db.session.commit()


# --- RUTAS ---

@app.route("/", methods=['GET', 'POST'])
def login():
    # 1. Si ya tiene sesión iniciada, lo mandamos al Dashboard DIRECTAMENTE
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))

    # 2. Si está intentando iniciar sesión
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')

        user = User.query.filter_by(username=username).first()

        if user and bcrypt.check_password_hash(user.password, password):
            login_user(user)
            # 3. Login exitoso -> Dashboard (Sin preguntar por el setup)
            return redirect(url_for('dashboard'))
        else:
            flash('Usuario o contraseña incorrectos', 'error')

    return render_template("index.html") # (O login.html, según como se llame tu archivo)

@app.before_request
def check_setup():
    if current_user.is_authenticated:
        # Si el usuario NO tiene nombre (es nuevo o incompleto)
        # Y no está intentando entrar al setup, ni salir, ni cargar imagenes...
        if not current_user.name and request.endpoint not in ['setup', 'logout', 'static', 'update_status']:
            flash('Por favor completa tu perfil primero.', 'info')
            return redirect(url_for('setup'))

@app.route("/register", methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user_exists = User.query.filter_by(username=username).first()
        if user_exists:
            flash('El nombre de usuario ya está en uso', 'error')
        else:
            hashed_password = bcrypt.generate_password_hash(password).decode('utf-8')
            new_user = User(username=username, password=hashed_password)
            db.session.add(new_user)
            db.session.commit()
            flash('Cuenta creada exitosamente. ¡Ahora inicia sesión!', 'success')
            return redirect(url_for('login'))

    return render_template("register.html")


@app.route("/dashboard")
@login_required
def dashboard():
    recent_courses = Course.query.filter_by(user_id=current_user.id) \
        .order_by(Course.updated_at.desc()).limit(6).all()
    recent_links = CourseLink.query.join(Course) \
        .filter(Course.user_id == current_user.id) \
        .order_by(CourseLink.id.desc()) \
        .limit(6).all()

    return render_template("dashboard.html",
                           name=current_user.username,
                           recent_courses=recent_courses,
                           recent_links=recent_links)  # <--- Enviamos los links


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))


@app.route("/setup", methods=['GET', 'POST'])
@login_required
def setup():
    if request.method == 'POST':
        # 1. Guardar Nombre y Género
        current_user.name = request.form.get('name')
        current_user.gender = request.form.get('gender')

        # 2. Guardar Universidad
        current_user.university = request.form.get('university')

        # 3. Guardar Cursos (NUEVA LÓGICA)
        # Recibimos una lista de inputs con el nombre 'courses[]'
        course_list = request.form.getlist('courses[]')

        # Filtramos vacíos y limitamos a 6 por seguridad (backend validation)
        valid_courses = [c.strip() for c in course_list if c.strip()][:6]

        for course_name in valid_courses:
            new_course = Course(
                name=course_name,
                student=current_user,
                notes=DEFAULT_COURSE_TEMPLATE
            )
            db.session.add(new_course)

        # 4. Foto de Perfil
        if 'profile_pic' in request.files:
            file = request.files['profile_pic']
            if file and file.filename != '':
                filename = secure_filename(file.filename)
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                current_user.profile_pic = filename

        # 5. Redes
        current_user.spotify = request.form.get('spotify')
        current_user.instagram = request.form.get('instagram')

        db.session.commit()
        return redirect(url_for('dashboard'))

    return render_template('setup.html')


@app.route("/update_time", methods=['POST'])
@login_required
def update_time():
    data = request.get_json()
    course_id = data.get('course_id')
    minutes = data.get('minutes')

    course = Course.query.get(course_id)
    if course and course.user_id == current_user.id:
        # 1. Sumar al total (Como antes)
        course.total_minutes += minutes
        course.updated_at = datetime.utcnow()

        # 2. NUEVO: Crear registro en el historial
        new_session = StudySession(
            user_id=current_user.id,
            course_id=course.id,
            minutes=minutes
        )
        db.session.add(new_session)

        new_log = StudyLog(user_id=current_user.id, course_id=course.id, minutes=minutes)
        db.session.add(new_log)

        db.session.commit()
        return jsonify({'success': True, 'new_total': course.total_minutes})

    return jsonify({'success': False}), 400

@app.route("/timer")
@login_required
def timer():
    return render_template('timer.html')


@app.route("/update_settings", methods=['POST'])
@login_required
def update_settings():
    data = request.get_json()
    new_target = data.get('target_minutes')
    if new_target:
        current_user.settings_focus_minutes = int(new_target)
        db.session.commit()
    return jsonify({'success': True})


@app.route("/profile")
@app.route("/profile/<username>")
@login_required
def profile(username=None):
    if not username:
        user = current_user
    else:
        user = User.query.filter_by(username=username).first_or_404()

    # 1. DATOS PARA EL CALENDARIO (Diccionario completo para navegar meses)
    study_data = {}
    for session in user.sessions:
        date_str = session.date.strftime('%Y-%m-%d')
        study_data[date_str] = study_data.get(date_str, 0) + session.minutes

    # 2. ACTIVIDAD SEMANAL (Para la lista de abajo)
    one_week_ago = datetime.utcnow() - timedelta(days=7)

    # Diccionario temporal para sumar minutos por curso esta semana
    weekly_map = {}

    for session in user.sessions:
        if session.date >= one_week_ago:
            # Si el curso existe (no fue borrado)
            if session.course:
                c_name = session.course.name
                if c_name not in weekly_map:
                    weekly_map[c_name] = 0
                weekly_map[c_name] += session.minutes

    # Convertimos a una lista ordenada para enviarla al HTML
    # Formato: [ {'name': 'Matemática', 'minutes': 120}, ... ]
    recent_courses = []
    for name, mins in weekly_map.items():
        recent_courses.append({'name': name, 'minutes': mins})

    # Ordenamos de mayor a menor tiempo
    recent_courses.sort(key=lambda x: x['minutes'], reverse=True)

    return render_template('profile.html', user=user, study_data=study_data, recent_courses=recent_courses)

# --- NUEVAS RUTAS DE AMISTAD (SOLICITUDES) ---

@app.route("/send_request", methods=['POST'])
@login_required
def send_request():
    target_username = request.form.get('target_user')
    target_user = User.query.filter_by(username=target_username).first()

    if not target_user:
        flash('Usuario no encontrado.', 'error')
        return redirect(request.referrer)

    if target_user == current_user:
        flash('No puedes enviarte solicitud a ti mismo.', 'error')
        return redirect(request.referrer)

    if current_user.is_friend(target_user):
        flash('¡Ya son amigos!', 'info')
        return redirect(request.referrer)

    if current_user.has_sent_request_to(target_user.id):
        flash('Ya enviaste una solicitud a este usuario.', 'warning')
        return redirect(request.referrer)

    if current_user.has_pending_request_from(target_user.id):
        flash('¡Ese usuario ya te envió una solicitud! Revisa tus pendientes.', 'info')
        return redirect(request.referrer)

    # Crear la solicitud
    new_req = FriendRequest(sender_id=current_user.id, receiver_id=target_user.id)
    db.session.add(new_req)
    db.session.commit()

    flash(f'Solicitud enviada a {target_user.username}', 'success')
    return redirect(request.referrer)


@app.route("/accept_request/<int:req_id>")
@login_required
def accept_request(req_id):
    req = FriendRequest.query.get_or_404(req_id)

    if req.receiver_id != current_user.id:
        flash('Acción no autorizada', 'error')
        return redirect(url_for('dashboard'))

    # Crear la amistad (Bidireccional)
    current_user.add_friend(req.sender)
    req.sender.add_friend(current_user)

    db.session.delete(req)
    db.session.commit()

    flash(f'¡Ahora eres amigo de {req.sender.username}!', 'success')
    return redirect(request.referrer)


@app.route("/decline_request/<int:req_id>")
@login_required
def decline_request(req_id):
    req = FriendRequest.query.get_or_404(req_id)

    if req.receiver_id != current_user.id:
        flash('Acción no autorizada', 'error')
        return redirect(url_for('dashboard'))

    db.session.delete(req)
    db.session.commit()
    flash('Solicitud rechazada.', 'info')
    return redirect(request.referrer)


# --- RUTAS DE ESTADO Y API ---

@app.route('/update_status', methods=['POST'])
@login_required
def update_status():
    data = request.get_json()
    activity = data.get('activity')
    current_user.last_seen = datetime.utcnow()
    if activity is not None:
        current_user.current_activity = activity
    db.session.commit()
    return jsonify({'success': True})


@app.route('/set_offline', methods=['POST'])
@login_required
def set_offline():
    current_user.last_seen = datetime.utcnow() - timedelta(minutes=5)
    current_user.current_activity = None
    db.session.commit()
    return jsonify({'success': True})


@app.route('/api/friends')
@login_required
def get_friends_status():
    friends_data = []
    for friend in current_user.friends:
        is_online = friend.is_online()
        friends_data.append({
            'username': friend.username,
            'profile_pic': friend.profile_pic,
            'university': friend.university or 'Estudiante',
            'bio': friend.bio or 'None',
            'is_online': is_online,
            'current_activity': friend.current_activity if is_online else None
        })
    return jsonify(friends_data)

# --- RUTAS DE EDICIÓN DE PERFIL ---

@app.route('/edit_profile', methods=['GET', 'POST'])
@login_required
def edit_profile():
    if request.method == 'POST':
        # 1. Actualizar Datos Básicos
        current_user.username = request.form.get('username')
        current_user.university = request.form.get('university')
        current_user.bio = request.form.get('bio')
        current_user.instagram = request.form.get('instagram')
        current_user.spotify = request.form.get('spotify')

        # 2. Actualizar Foto (Si subieron una nueva)
        if 'profile_pic' in request.files:
            file = request.files['profile_pic']
            if file.filename != '':
                filename = secure_filename(file.filename)
                # Guardar en la carpeta configurada
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                current_user.profile_pic = filename

        try:
            db.session.commit()
            flash('¡Perfil actualizado correctamente!', 'success')
            return redirect(url_for('profile'))
        except:
            db.session.rollback()
            flash('Error: Ese nombre de usuario ya está en uso.', 'error')

    return render_template('edit_profile.html')


@app.route('/add_course_profile', methods=['POST'])
@login_required
def add_course_profile():
    # VERIFICACIÓN DE LÍMITE
    if len(current_user.courses) >= 6:
        flash('Has alcanzado el límite de 6 cursos.', 'error')
        return redirect(url_for('edit_profile'))

    course_name = request.form.get('new_course')
    if course_name:
        new_course = Course(
            name=course_name,
            student=current_user,
            notes=DEFAULT_COURSE_TEMPLATE
        )
        db.session.add(new_course)
        db.session.commit()
        flash(f'Curso "{course_name}" agregado.', 'success')

    return redirect(url_for('edit_profile'))

@app.route('/delete_course/<int:course_id>')
@login_required
def delete_course(course_id):
    course = Course.query.get_or_404(course_id)
    # Seguridad: Solo borrar si el curso es mío
    if course.user_id == current_user.id:
        db.session.delete(course)
        db.session.commit()
        flash('Curso eliminado.', 'info')
    return redirect(url_for('edit_profile'))

@app.context_processor
def inject_now():
    return {'now': datetime.utcnow()}


# --- RUTAS PARA PÁGINAS DE CURSO (TIPO NOTION) ---

# 1. Ver la página del curso
@app.route("/course/<int:course_id>")
@login_required
def view_course(course_id):
    course = Course.query.get_or_404(course_id)
    if course.user_id != current_user.id:
        flash('No tienes permiso.', 'error')
        return redirect(url_for('dashboard'))

    # Si ya tiene notas (la plantilla que guardamos al crear), las usa.
    # Si está vacío (None o ""), usa la plantilla por defecto.
    content = course.notes if course.notes else DEFAULT_COURSE_TEMPLATE

    # Pasamos 'content' como variable separada, o usamos course.notes en el HTML
    # Para ser consistentes con el HTML que ya tienes:
    return render_template('course_page.html', course=course, default_content=content)


# 2. API para Auto-guardar Notas (Recibe JSON desde JS)
@app.route("/api/save_notes/<int:course_id>", methods=['POST'])
@login_required
def save_course_notes(course_id):
    course = Course.query.get_or_404(course_id)
    if course.user_id != current_user.id:
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403

    data = request.get_json()
    # Guardamos el HTML que nos envía el editor Quill
    course.notes = data.get('notes_html')
    course.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify({'success': True})


# 3. Agregar un Enlace
@app.route("/course/<int:course_id>/add_link", methods=['POST'])
@login_required
def add_course_link(course_id):
    course = Course.query.get_or_404(course_id)
    if course.user_id != current_user.id: return redirect(url_for('dashboard'))

    title = request.form.get('link_title')
    url = request.form.get('link_url')
    category = request.form.get('link_category')

    if title and url and category:
        if not url.startswith(('http://', 'https://')):
            url = 'https://' + url

        # --- LÓGICA DE PREVIEW (SCRAPING) ---
        image_url = None
        description = None

        try:
            # Visitamos la web (timeout de 3s para que no se cuelgue)
            headers = {'User-Agent': 'Mozilla/5.0'}  # Para parecer un navegador real
            response = requests.get(url, headers=headers, timeout=3)

            if response.status_code == 200:
                soup = BeautifulSoup(response.content, 'html.parser')

                # 1. Buscar Imagen (Open Graph o Twitter Card)
                og_image = soup.find("meta", property="og:image")
                if og_image:
                    image_url = og_image.get("content")

                # 2. Buscar Descripción
                og_desc = soup.find("meta", property="og:description")
                if og_desc:
                    description = og_desc.get("content")

                # Si no hay descripción OG, intentar con la standard
                if not description:
                    meta_desc = soup.find("meta", attrs={"name": "description"})
                    if meta_desc:
                        description = meta_desc.get("content")

                # Recortar descripción si es muy larga
                if description and len(description) > 100:
                    description = description[:97] + "..."

        except Exception as e:
            print(f"Error scraping: {e}")
            # Si falla, no pasa nada, se guarda sin preview

        # Guardar en DB
        new_link = CourseLink(
            title=title,
            url=url,
            category=category,
            course=course,
            image_url=image_url,  # <--- Guardamos foto
            description=description  # <--- Guardamos desc
        )

        course.updated_at = datetime.utcnow()
        db.session.add(new_link)
        db.session.commit()
        flash('Recurso agregado.', 'success')

    return redirect(url_for('view_course', course_id=course_id))


# 4. Borrar un enlace
@app.route("/delete_link/<int:link_id>")
@login_required
def delete_course_link(link_id):
    link = CourseLink.query.get_or_404(link_id)
    # Verificar propiedad a través del curso padre
    if link.course.user_id == current_user.id:
        db.session.delete(link)
        db.session.commit()
        flash('Enlace eliminado.', 'info')

    return redirect(url_for('view_course', course_id=link.course.id))


# --- NUEVA RUTA: MAOMAO RECAP ---
@app.route('/recap')
@login_required
def recap():
    today = datetime.utcnow()

    # Calcular el inicio de la SEMANA ACTUAL (Lunes)
    current_week_start = today - timedelta(days=today.weekday())
    current_week_start = current_week_start.replace(hour=0, minute=0, second=0, microsecond=0)

    # Calcular la SEMANA PASADA (Lunes pasado -> Domingo pasado)
    # Al usar fechas fijas pasadas, los datos no cambiarán aunque estudies hoy.
    last_week_start = current_week_start - timedelta(days=7)
    last_week_end = current_week_start  # El límite es el lunes actual

    # Obtener logs de ESA semana
    logs = StudyLog.query.filter(
        StudyLog.user_id == current_user.id,
        StudyLog.date >= last_week_start,
        StudyLog.date < last_week_end
    ).all()

    # Calcular total minutos semana
    weekly_minutes = sum(log.minutes for log in logs)

    # Agrupar por curso
    course_map = {}
    for log in logs:
        if log.course:
            name = log.course.name
            course_map[name] = course_map.get(name, 0) + log.minutes

    # Convertir a lista y ordenar por tiempo (Top 4 para que quepa en el diseño)
    courses_sorted = sorted(course_map.items(), key=lambda x: x[1], reverse=True)[:4]

    # Formatear fechas en español (Ej: "09-15 feb")
    months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
    start_day = last_week_start.day
    end_day = (last_week_end - timedelta(days=1)).day
    month_name = months[last_week_start.month - 1]

    date_str = f"{start_day:02d}-{end_day:02d} {month_name}"

    return render_template('recap.html',
                           minutes=weekly_minutes,
                           courses=courses_sorted,
                           date_str=date_str)

@app.template_filter('time_ago')
def time_ago(date):
    if not date: return ""
    now = datetime.utcnow()
    diff = now - date

    seconds = diff.total_seconds()
    minutes = int(seconds // 60)
    hours = int(minutes // 60)
    days = int(hours // 24)

    if seconds < 60: return "Hace unos segundos"
    if minutes < 60: return f"Hace {minutes} min"
    if hours < 24: return f"Hace {hours} horas"
    if days == 1: return "Ayer"
    if days < 7: return f"Hace {days} días"
    if days < 30: return f"Hace {int(days // 7)} sem"
    return date.strftime('%d %b %Y')

@app.after_request
def add_header(response):
    """
    Le dice al navegador que nunca guarde en caché las páginas generadas.
    Esto obliga a que siempre pida la información fresca del servidor
    para el usuario que está logueado en ese momento.
    """
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    response.headers['Cache-Control'] = 'public, max-age=0'
    return response

if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(debug=True)