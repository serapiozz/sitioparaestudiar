from flask import Flask, render_template, redirect, url_for, request, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from flask_bcrypt import Bcrypt
import os
from werkzeug.utils import secure_filename

app = Flask(__name__)

# --- Configuración ---
app.config['SECRET_KEY'] = 'una_llave_secreta_muy_dificil'  # Necesario para sesiones y seguridad
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'  # Aquí se creará tu archivo DB
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'static/profile_pics'
app.config['ALLOWED_EXTENSIONS'] = {'png', 'jpg', 'jpeg', 'gif'}

db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'  # Si no estás logueado, te manda aquí


# --- Modelo de Base de Datos (Tabla Usuario) ---
class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(20), nullable=False, unique=True)
    password = db.Column(db.String(80), nullable=False)
    # Nuevos campos de perfil
    university = db.Column(db.String(100), nullable=True)
    profile_pic = db.Column(db.String(120), nullable=False, default='default.jpg')
    spotify = db.Column(db.String(200), nullable=True)
    instagram = db.Column(db.String(200), nullable=True)
    is_setup_complete = db.Column(db.Boolean, default=False) # Para saber si ya configuró su cuenta
    # Relación con cursos
    courses = db.relationship('Course', backref='student', lazy=True)
    settings_focus_minutes = db.Column(db.Integer, default=45)

class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False) # Ej: "Macroeconomía", "Excel Avanzado"
    total_minutes = db.Column(db.Integer, default=0) # Acumulador de tiempo estudiado
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

# --- Cargar usuario para Flask-Login ---
@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# --- Rutas ---

@app.route("/", methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        # Aquí también es bueno validar si ya configuró, por si entra directo a "/"
        if not current_user.is_setup_complete:  # <--- NUEVO
            return redirect(url_for('setup'))  # <--- NUEVO
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')

        user = User.query.filter_by(username=username).first()

        if user and bcrypt.check_password_hash(user.password, password):
            login_user(user)

            # --- AQUÍ ESTÁ EL CAMBIO PRINCIPAL ---
            if not user.is_setup_complete:  # <--- Verificamos si es nuevo
                return redirect(url_for('setup'))  # <--- Lo mandamos a configurar
            # -------------------------------------

            return redirect(url_for('dashboard'))  # Si ya configuró, va al dashboard
        else:
            flash('Usuario o contraseña incorrectos', 'error')

    return render_template("index.html")




@app.route("/register", methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')

        # Verificamos si el usuario ya existe
        user_exists = User.query.filter_by(username=username).first()
        if user_exists:
            flash('El nombre de usuario ya está en uso', 'error')
        else:
            # Encriptamos la contraseña
            hashed_password = bcrypt.generate_password_hash(password).decode('utf-8')
            new_user = User(username=username, password=hashed_password)
            db.session.add(new_user)
            db.session.commit()
            flash('Cuenta creada exitosamente. ¡Ahora inicia sesión!', 'success')
            return redirect(url_for('login'))

    return render_template("register.html")


@app.route("/dashboard")
@login_required  # Protege esta ruta
def dashboard():
    return render_template("dashboard.html", name=current_user.username)


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))


@app.route("/setup", methods=['GET', 'POST'])
@login_required
def setup():
    if request.method == 'POST':
        # Guardar datos básicos
        current_user.university = request.form.get('university')
        current_user.spotify = request.form.get('spotify')
        current_user.instagram = request.form.get('instagram')

        # Manejo de Cursos (El usuario los ingresa separados por comas, ej: "Econometría, Finanzas")
        courses_text = request.form.get('courses')
        if courses_text:
            course_list = [c.strip() for c in courses_text.split(',')]
            for course_name in course_list:
                new_course = Course(name=course_name, student=current_user)
                db.session.add(new_course)

        # Manejo de Foto (Simplificado)
        if 'profile_pic' in request.files:
            file = request.files['profile_pic']
            if file.filename != '':
                filename = secure_filename(file.filename)
                # Asegúrate de crear la carpeta static/profile_pics manualmente antes
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                current_user.profile_pic = filename

        current_user.is_setup_complete = True
        db.session.commit()
        return redirect(url_for('dashboard'))

    return render_template('setup.html')


from flask import jsonify


@app.route("/update_time", methods=['POST'])
@login_required
def update_time():
    data = request.get_json()
    course_id = data.get('course_id')
    minutes = data.get('minutes')  # Generalmente 25 min

    course = Course.query.get(course_id)
    if course and course.user_id == current_user.id:
        course.total_minutes += minutes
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

# --- Inicializar la DB ---
if __name__ == "__main__":
    with app.app_context():
        db.create_all()  # Crea el archivo database.db si no existe
    app.run(debug=True)