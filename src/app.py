from flask import Flask, app, request, jsonify, render_template, redirect, url_for,flash, make_response, current_app,send_from_directory,send_file,abort
from numpy import imag
from forms import loginform, contactsForm, registerform
from flask_login import LoginManager, login_user, logout_user, current_user, login_required
from config import config
from flask_mysqldb import MySQL
from entities.ModelUser import ModelUser
from utils.security import Security
from utils.ficha_pdf import create_vehicle_pdf
from utils.gallery_thumbnails import cached_card_photo, cached_thumbnail, source_photo
from io import BytesIO
from hashlib import sha256
from PIL import Image
from werkzeug.utils import secure_filename
from flask_toastr import Toastr
import os
import shutil
import json
from uuid import uuid4
from datetime import date




app = Flask(__name__)

app.config.from_object(config["dev"])

db = MySQL(app)

toastr = Toastr(app)


# Define la ruta absoluta donde Render monta el disco persistente
DISCO_RENDER = '/var/data'


login_manager = LoginManager(app)

@app.context_processor
def inject_toastr():
    return dict(toastr=toastr)

@login_manager.user_loader
def load_user(id):
    return ModelUser.get_by_id(db, id)
        
@app.route('/uploads/<path:filename>')
def uploaded_file(filename):
    return send_from_directory(os.path.join(DISCO_RENDER, 'uploads'), filename)


@app.route('/miniaturas/<path:filename>')
def gallery_thumbnail(filename):
    source = source_photo(os.path.join(DISCO_RENDER, 'uploads'), filename)
    if source is None:
        abort(404)
    try:
        stat = source.stat()
        data = cached_thumbnail(str(source), stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError, Image.DecompressionBombError):
        # An unsupported or damaged original must not break the gallery.
        return redirect(url_for('uploaded_file', filename=filename))
    return send_file(BytesIO(data), mimetype='image/jpeg',
                     download_name='miniatura.jpg', conditional=True,
                     etag=sha256(data).hexdigest(), max_age=0,
                     last_modified=stat.st_mtime)

@app.route('/fotos-tarjeta/<path:filename>')
def card_photo(filename):
    source = source_photo(os.path.join(DISCO_RENDER, 'uploads'), filename)
    if source is None:
        abort(404)
    try:
        stat = source.stat()
        data = cached_card_photo(str(source), stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError, Image.DecompressionBombError):
        # Unsupported inputs retain the original. No upload is rewritten.
        return uploaded_file(filename)
    if data is None:
        # Keep small/already optimized or transparent/animated originals intact.
        return uploaded_file(filename)
    return send_file(BytesIO(data), mimetype='image/jpeg',
                     download_name='foto-tarjeta.jpg', conditional=True,
                     etag=sha256(data).hexdigest(), max_age=0,
                     last_modified=stat.st_mtime)


def card_photo_url(filename):
    if not filename:
        return url_for('static', filename='img/no_image.webp')
    return url_for('card_photo', filename=filename.replace('\\\\', '/').replace('\\', '/'))


@app.route("/solicitudes", methods=["GET"])
def solicitudes():
    if not current_user.is_authenticated:
        return redirect("/")
    
    solicitudes = ModelUser.obtener_mensajes(db)
    return render_template("mensajes_admin.html", solicitudes=solicitudes)

@app.route("/register", methods=["GET", "POST"])
def register():
    registerForm = registerform()
    if request.method == "GET":
        if not current_user.is_authenticated:
            return redirect("/")
        return render_template("register.html", form=registerForm)

    if request.method == "POST":
        nombre = request.form["nombre"]
        correo = request.form["email"]
        contraseña = request.form["password"]
        es_super_admin = request.form.get("es_super_admin", False)
        
        if ModelUser.register(db, nombre, correo, contraseña, es_super_admin):
            flash("Usuario registrado con éxito", "success")
            return redirect(url_for("login"))
        else:
            flash("Error al registrar el usuario", "danger")

@app.route("/contacto", methods=["POST", "GET"])
def contacto():

    contactForm = contactsForm()
    
    if request.method == "POST":
            if contactForm.validate_on_submit():
                nombre = request.form["nombre"]
                email = request.form["email"]
                telefono = request.form["telefono"]
                motivo = request.form["motivo"]
                descripcion = request.form["descripcion"]
                
                ModelUser.enviar_contacto(db, nombre, email, telefono, motivo, descripcion)
                flash("Mensaje enviado con éxito", "success")
                return redirect(url_for("contacto"))
            else:
                flash("Error al enviar el mensaje", "danger")
                return render_template("contacto.html", form=contactForm)
    if request.method == "GET":
        return render_template("contacto.html", form=contactForm)

@app.route("/mensaje/<int:id>", methods=["GET"])
def eliminar_mensaje(id):
    if not current_user.is_authenticated:
        return redirect("/")
    
    ModelUser.eliminar_mensaje(db, id)
    flash("Mensaje eliminado con éxito", "success")
    return redirect(url_for("ver_mensajes"))

@app.route("/mensaje", methods=["GET"])
def ver_mensajes():
    if not current_user.is_authenticated:
        return redirect("/")
    
    mensajes = ModelUser.obtener_mensajes(db)
    
    return render_template("mensajes_admin.html", mensajes=mensajes)


@app.route("/somos", methods=["GET"])
def somos():
    return render_template("somos.html")

@app.route("/vender", methods=["GET"])
def vender():
    return render_template("vender.html")

@app.route("/financiacion", methods=["GET"])
def financiacion():
    return render_template("financiacion.html")

@app.route("/coche/<id>", methods=["GET"])
def coche(id):
    obtener_coche = ModelUser.obtener_coche(db, id)
    obtener_fotos = ModelUser.obtener_fotos(db, id)

    if not obtener_coche:
        flash("Coche no encontrado", "warning")
        return redirect(url_for("home"))

    imagenes_limpias = [
    (f[0].replace("\\", "/") if f[0] else None)
    for f in obtener_fotos
    ]

    datos = dict(zip(obtener_coche[1], obtener_coche[0]))
    
    return render_template("coche.html", datos=datos, images=imagenes_limpias)



@app.route("/coche/<int:id>/ficha.pdf", methods=["GET"])
def ficha_vehiculo(id):
    coche = ModelUser.obtener_coche(db, id)
    if not coche or not coche[0]:
        abort(404)
    datos = dict(zip(coche[1], coche[0]))
    fotos = ModelUser.obtener_fotos(db, id) or []
    pdf = create_vehicle_pdf(
        datos, fotos, os.path.join(DISCO_RENDER, "uploads"),
        os.path.join(app.static_folder, "img", "logo.webp"),
        os.path.join(app.static_folder, "img", "no_image.webp"),
    )
    nombre = secure_filename(f"VALENCARS-{datos.get('marca', '')}-{datos.get('modelo', '')}-{id}") or f"VALENCARS-{id}"
    respuesta = send_file(pdf, mimetype="application/pdf", as_attachment=True,
                          download_name=f"{nombre}.pdf", max_age=0)
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


@app.route("/", methods=["GET"])
def inicio():
    resultado = ModelUser.obtener_coches_con_foto_principal_paginados(
        db, page=1, per_page=4, random_seed=int(date.today().strftime("%Y%m%d"))
    )
    coches_inicio = [list(coche) for coche in resultado["coches"]]

    # Cargar las fotografías de cada vehículo destacado para reutilizar la galería del catálogo
    fotos_inicio = {}
    ids_coches = [coche[0] for coche in coches_inicio]
    if ids_coches:
        placeholders = ','.join(['%s'] * len(ids_coches))
        cursor = db.connection.cursor()
        cursor.execute(
            f"SELECT coche_id, ruta FROM fotos WHERE coche_id IN ({placeholders}) ORDER BY coche_id, orden ASC, id ASC",
            ids_coches
        )
        for coche_id, ruta in cursor.fetchall():
            if ruta:
                fotos_inicio.setdefault(coche_id, []).append(card_photo_url(ruta))
        cursor.close()

    for coche in coches_inicio:
        if not fotos_inicio.get(coche[0]):
            fotos_inicio[coche[0]] = [card_photo_url(coche[6])]

    marcas = ModelUser.obtener_marcas_unicas(db)
    return render_template("inicio.html", coches=coches_inicio, fotos_inicio=fotos_inicio, marcas=marcas)

@app.route("/catalogo", methods=["GET", "POST"])
def catalogo():
    # Obtener parámetros (POST tiene prioridad sobre GET)
    filtros = {
        'marca': request.form.get('marca', request.args.get('marca', '')),
        'precio_min': request.form.get('precio_contado_min', request.args.get('precio_contado_min', '')),
        'precio_max': request.form.get('precio_contado_max', request.args.get('precio_contado_max', '')),
        'anio_min': request.form.get('anio_min', request.args.get('anio_min', '')),
        'anio_max': request.form.get('anio_max', request.args.get('anio_max', '')),
        'combustible': request.form.get('combustible', request.args.get('combustible', '')),
        'tipo': request.form.get('tipo', request.args.get('tipo', '')),
        'cambio': request.form.get('cambio', request.args.get('cambio', ''))
    }
    
    # Paginación (siempre por GET)
    page = request.args.get('page', 1, type=int)
    per_page = 15

    # Obtener datos con filtros
    coches_data = ModelUser.obtener_coches_con_foto_principal_paginados(
        db,
        marca=filtros['marca'],
        precio_min=filtros['precio_min'],
        precio_max=filtros['precio_max'],
        anio_min=filtros['anio_min'],
        anio_max=filtros['anio_max'],
        combustible=filtros['combustible'],
        tipo=filtros['tipo'],
        cambio=filtros['cambio'],
        page=page,
        per_page=per_page
    )

    coches_limpios = [list(coche) for coche in coches_data['coches']]

    # Cargar en una sola consulta todas las fotos ordenadas de los vehículos de esta página
    fotos_catalogo = {}
    ids_coches = [coche[0] for coche in coches_limpios]
    if ids_coches:
        placeholders = ','.join(['%s'] * len(ids_coches))
        cursor = db.connection.cursor()
        cursor.execute(
            f"SELECT coche_id, ruta FROM fotos WHERE coche_id IN ({placeholders}) ORDER BY coche_id, orden ASC, id ASC",
            ids_coches
        )
        for coche_id, ruta in cursor.fetchall():
            if ruta:
                fotos_catalogo.setdefault(coche_id, []).append(card_photo_url(ruta))
        cursor.close()

    # Si un vehículo no tiene registros en la tabla de fotos, conservar su imagen principal
    for coche in coches_limpios:
        fotos_catalogo.setdefault(coche[0], [card_photo_url(coche[6])])

    # Obtener opciones para filtros
    marcas = ModelUser.obtener_marcas_unicas(db)
    combustibles = ModelUser.obtener_combustibles_unicos(db)
    tipos = ModelUser.obtener_tipos_unicos(db)
    cambios = ModelUser.obtener_cambios_unicos(db)

    return render_template("catalogo.html",
                        coches=coches_limpios,
                        fotos_catalogo=fotos_catalogo,
                        marcas=marcas,
                        combustibles=combustibles,
                        tipos=tipos,
                        cambios=cambios,
                        filtros_actuales=filtros,
                        pagination={
                            'page': page,
                            'pages': coches_data['total_pages'],
                            'total': coches_data['total_count'],
                            'per_page': per_page
                        })


@app.route('/panel/editar/<int:coche_id>', methods=['GET', 'POST'])
def editar_coche(coche_id):
    if not current_user.is_authenticated:
        return redirect(url_for('login'))
    if request.method == 'POST':
        datos = request.form.to_dict()
        fotos = [foto for foto in request.files.getlist('fotos[]') if foto and foto.filename]
        orden_enviado = request.form.get('orden_fotos')
        cursor = db.connection.cursor()
        archivos_guardados = []
        try:
            cursor.execute("SELECT id FROM fotos WHERE coche_id = %s ORDER BY orden, id", (coche_id,))
            ids_existentes = [row[0] for row in cursor.fetchall()]
            referencias = {'existing:' + str(foto_id): foto_id for foto_id in ids_existentes}
            nuevas_claves = ['new:' + str(i) for i in range(len(fotos))]
            claves_esperadas = list(referencias) + nuevas_claves
            if orden_enviado:
                try:
                    orden = json.loads(orden_enviado)
                except (ValueError, TypeError):
                    orden = None
                if (not isinstance(orden, list) or
                        not all(isinstance(clave, str) for clave in orden) or
                        len(orden) != len(claves_esperadas) or
                        set(orden) != set(claves_esperadas)):
                    return "El orden de fotos no coincide con el vehículo. Vuelve a abrir la edición e inténtalo de nuevo.", 400
            else:
                orden = claves_esperadas

            carpeta_final = os.path.join(DISCO_RENDER, 'uploads', str(coche_id))
            os.makedirs(carpeta_final, exist_ok=True)
            for i, foto in enumerate(fotos):
                filename = uuid4().hex + os.path.splitext(secure_filename(foto.filename))[1][:15]
                ruta_destino = os.path.join(carpeta_final, filename)
                archivos_guardados.append(ruta_destino)
                foto.save(ruta_destino)
                ruta_relativa = f'{coche_id}/{filename}'
                cursor.execute(
                    "INSERT INTO fotos (coche_id, ruta, orden) VALUES (%s, %s, %s)",
                    (coche_id, ruta_relativa, orden.index(nuevas_claves[i]))
                )
                referencias[nuevas_claves[i]] = cursor.lastrowid

            for posicion, clave in enumerate(orden):
                cursor.execute("UPDATE fotos SET orden = %s WHERE id = %s AND coche_id = %s",
                               (posicion, referencias[clave], coche_id))

            # actualizar_coche confirma en la misma conexión los datos y las fotos.
            ModelUser.actualizar_coche(db, coche_id, datos, fotos)
        except Exception:
            db.connection.rollback()
            for ruta in archivos_guardados:
                try:
                    os.remove(ruta)
                except OSError:
                    pass
            app.logger.exception("No se pudo actualizar el vehículo y sus fotos")
            return "No se pudieron guardar los cambios. Vuelve a intentarlo.", 500
        finally:
            cursor.close()
        flash('Coche actualizado correctamente', 'success')
        return redirect(url_for('ver_vehiculos'))

    else:
        coche = ModelUser.obtener_coche_por_id(db, coche_id)
        fotos = ModelUser.obtener_fotos_por_coche(db, coche_id)
        if not coche:
            flash('Coche no encontrado', 'warning')
            return redirect(url_for('panel_admin'))
        return render_template('editar_coche.html', coche=coche, fotos=fotos)


@app.route('/panel/eliminar-foto/<int:foto_id>', methods=['DELETE'])
def eliminar_foto(foto_id):
    if not current_user.is_authenticated:
        return jsonify({'success': False, 'error': 'No autorizado'}), 401
    ModelUser.eliminar_foto(db, foto_id)
    return jsonify({'success': True}), 200


@app.route('/panel/ordenar-fotos/<int:coche_id>', methods=['POST'])
def ordenar_fotos(coche_id):
    if not current_user.is_authenticated:
        return jsonify({'success': False, 'error': 'No autorizado'}), 401
    payload = request.get_json(silent=True) or {}
    foto_ids = payload.get('foto_ids')
    if not isinstance(foto_ids, list) or not all(type(foto_id) is int for foto_id in foto_ids):
        return jsonify({'success': False, 'error': 'Orden de fotos no válido'}), 400
    if len(foto_ids) != len(set(foto_ids)):
        return jsonify({'success': False, 'error': 'Hay fotos repetidas'}), 400
    cursor = db.connection.cursor()
    try:
        cursor.execute("SELECT id FROM fotos WHERE coche_id = %s", (coche_id,))
        ids_existentes = {row[0] for row in cursor.fetchall()}
        if set(foto_ids) != ids_existentes:
            return jsonify({'success': False, 'error': 'La lista de fotos no coincide con este vehículo'}), 400
        for posicion, foto_id in enumerate(foto_ids):
            cursor.execute("UPDATE fotos SET orden = %s WHERE id = %s AND coche_id = %s", (posicion, foto_id, coche_id))
        db.connection.commit()
        return jsonify({'success': True}), 200
    except Exception:
        db.connection.rollback()
        app.logger.exception("No se pudo guardar el orden de las fotos")
        return jsonify({'success': False, 'error': 'No se pudo guardar el orden'}), 500
    finally:
        cursor.close()


@app.route("/login", methods=["GET", "POST"])
def login():
    loginForm = loginform()

    if request.method == "POST":
        email = request.form["email"]
        password = request.form["password"]
        logged_user = ModelUser.login(db, email, password)
        if logged_user:
            jwt_token = Security.generate_token(logged_user)
            login_user(logged_user)
            response = make_response(redirect(url_for("panel")))
            response.set_cookie("jwt_token", jwt_token, httponly=True, secure=True, samesite="Lax")
            return response
        else:
            flash("Invalid credentials", "danger")

    return render_template("login.html", form=loginForm)


@app.route("/panel", methods=["GET", "POST"])
def panel():
    token = request.cookies.get("jwt_token")
    has_access = Security.verify_token(token)

    if not has_access:
        flash("Sesion no válida. Inicia sesion nuevamente", "warning")
        return redirect(url_for("login"))

    if request.method == 'GET':
        if not current_user.is_authenticated:
            return redirect(url_for("login"))
        return render_template("panel.html")

    if request.method == "POST":
        marca = request.form.get('marca')
        modelo = request.form.get('modelo')
        anio = request.form.get('ano')
        precio_contado = request.form.get('precio_contado')
        precio_financiado = request.form.get('precio_financiado')
        estado = request.form.get('estado')
        descripcion = request.form.get('comentario')
        motor = request.form.get('motor')
        consumo = None
        cambio = request.form.get('cambio')
        combustible = request.form.get('combustible')
        kilometros = request.form.get('kilometros')
        puertas = request.form.get('puertas')
        plazas = request.form.get('plazas')
        tipo = request.form.get('tipo')

        coche_id = ModelUser.agregar_coche(
            db, marca, modelo, anio, precio_contado, precio_financiado, estado,
            descripcion, motor, consumo, cambio,
            combustible, kilometros, puertas, plazas, tipo
        )

        if not coche_id:
            flash("Error al insertar el coche", "danger")
            return redirect(url_for('panel'))

        carpeta_final = os.path.join(DISCO_RENDER, "uploads", str(coche_id))
        os.makedirs(carpeta_final, exist_ok=True)
        cursor = db.connection.cursor()

        fotos = request.files.getlist('fotos[]')
        for foto in fotos:
            if foto and foto.filename != '':
                filename = secure_filename(foto.filename)
                ruta_destino = os.path.join(carpeta_final, filename)

                try:
                    foto.save(ruta_destino)
                except Exception as e:
                    print(f"Error guardando imagen: {e}")

                ruta_relativa = os.path.join(str(coche_id), filename).replace('\\', '/')
                cursor.execute("SELECT COALESCE(MAX(orden), -1) + 1 FROM fotos WHERE coche_id = %s", (coche_id,))
                siguiente_orden = cursor.fetchone()[0]
                cursor.execute("INSERT INTO fotos (coche_id, ruta, orden) VALUES (%s, %s, %s)", (coche_id, ruta_relativa, siguiente_orden))


        db.connection.commit()

        flash("Coche e imágenes insertados correctamente", "success")
        return redirect(url_for('panel'))


@app.route('/vehiculos', methods=["POST", "GET"])
def ver_vehiculos():
    if not current_user.is_authenticated:
        return redirect("/")
    else:
        cur = db.connection.cursor()

        # Obtener todos los coches
        cur.execute("SELECT * FROM coches")
        coches = cur.fetchall()

        # Obtener todas las fotos
        cur.execute("SELECT coche_id, ruta FROM fotos ORDER BY coche_id, orden, id")
        fotos = cur.fetchall()
        cur.close()

        # Agrupar fotos por id_coche
        fotos_por_coche = {}
        for foto in fotos:
            id_coche = foto[0]
            ruta = foto[1].replace("\\", "/")  # corregimos las barras
            if id_coche not in fotos_por_coche:
                fotos_por_coche[id_coche] = []
            fotos_por_coche[id_coche].append(ruta)
            

            # Convertir lista de tuplas a lista de listas + añadir fotos
        coches_con_fotos = []
        for coche in coches:
            id_coche = coche[0]
            fotos = fotos_por_coche.get(id_coche, [])
            coches_con_fotos.append((coche, fotos))
        print(coches_con_fotos)

        return render_template('vehiculos.html', coches=coches_con_fotos)

@app.route("/eliminar_vehiculo/<int:id>" , methods=["POST", "GET"])
def eliminar_vehiculo(id):
    if not current_user.is_authenticated:
        return redirect("/")
    else:
        # Eliminar el coche de la base de datos
        ModelUser.eliminar_coche(db, id)

        # Eliminar la carpeta del coche
        carpeta_vehiculo = os.path.join("static/uploads", str(id))
        if os.path.exists(carpeta_vehiculo):
            shutil.rmtree(carpeta_vehiculo)

        flash("Vehículo eliminado con éxito", "success")
        return redirect(url_for("ver_vehiculos"))

@app.errorhandler(404)
def pagina_no_encontrada(e):
    return render_template("404.html"), 404

@app.route("/cerrar_sesion", methods=["GET"])
def logout():
    logout_user()
    flash("sesion cerrada con exito", "success")
    return redirect(url_for("login"))

if __name__ == '__main__':
    app.run()
