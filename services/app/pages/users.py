import csv
from datetime import datetime
from io import StringIO
import logging
import os
import tempfile
from flask import Blueprint, current_app, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_required
import requests
from sqlalchemy import func, select
from models.model import get_db, User
from pages.auth import tenant_filter
from pages.auth import admin_required, effective_tenant_id, tenant_filter, redirect_tid

users_bp = Blueprint('users_bp', __name__, template_folder='../templates/users')

logger = logging.getLogger("users")

def get_session():
    return get_db()


def tenant_id():
    return effective_tenant_id()


def scoped(query):
    """Список пользователей компании (ТЗ п.3).

    Без фильтра любой вошедший оператор мог видеть и редактировать учётки
    чужих компаний, включая смену пароля.
    """
    return tenant_filter(query, User.tenant_id)


@users_bp.route('/users')
@login_required
@admin_required
def show_users():
    """
    Обработчик для отображения списка пользователей.

    Returns:
        Response: Ответ сервера.
    """
    with get_session() as session:
        users = scoped(session.query(User)).all()
        return render_template('users.html',
                                users=users,
                                modules = current_app.config['modules'])


@users_bp.route('/users/new', methods=['GET', 'POST'])
@login_required
@admin_required
def create_user():
    """
    Обработчик для создания нового пользователя.

    Returns:
        Response: Ответ сервера.
    """
    # Получаем список существующих отделов
    with get_session() as session:
        if request.method == 'POST':
            # Получаем данные из формы
            username = request.form['username']
            fio = request.form['fio']
            phone = request.form['phone']
            password = request.form['password'].strip()

            if not password:
                flash('Пароль не может быть пустым.', 'danger')
                return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
            
            # Создаем нового пользователя
            user = User(username=username, fio=fio, phone=phone,
                        tenant_id=tenant_id())
            user.set_password(password)
            user.updated_at = datetime.now()

            try:
                session.add(user)
                session.commit()
                flash(f'Пользователь [{user.username}] успешно создан!', 'success')
                return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
            except Exception as e:
                session.rollback()
                flash(f'Ошибка при создании пользователя [{user.username}]: {e}', 'danger')

    return render_template('user_edit.html', 
                            user = None, 
                            modules = current_app.config['modules'])


@users_bp.route('/users/edit/<int:id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_user(id):
    """
    Обработчик для редактирования пользователя.

    Args:
        id (int): Идентификатор пользователя, которого нужно редактировать.

    Returns:
        Response: Ответ сервера.
    """
    with get_session() as session:
        
        user = scoped(session.query(User)).filter(User.id == id).first()        
        if not user:
            flash('Пользователь не найден.', 'danger')
            return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
        
        if request.method == 'POST':
            # Получаем данные из формы
            user.fio = request.form['fio']
            user.phone = request.form['phone']
            password = request.form['password'].strip()
            # user.updated_at = datetime.now()

            # Проверяем, если пароль введен и не пустая строка
            if password:
                user.set_password(password)
                
            session.commit()
            
            flash(f'Пользователь [{user.username}] успешно обновлен!', 'success')
            return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
        
        return render_template('user_edit.html', 
                                user = user, 
                                modules = current_app.config['modules'])


@users_bp.route('/users/delete/<int:id>', methods=['GET', 'POST'])
@login_required
@admin_required
def delete_user(id):
    """
    Обработчик для удаления пользователя.

    Args:
       id (int): Идентификатор пользователя, которого нужно удалить.

    Returns:
       Response: Ответ сервера.
    """
    with get_session() as session:

        user = scoped(session.query(User)).filter(User.id == id).first()        
        if not user:
            flash('Пользователь не найден.', 'danger')
            return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
        
        if request.method == 'POST':
            if current_user.id == user.id:
                flash('Вы не можете удалить самого себя.', 'danger')
                return redirect_tid('users_bp.show_users', panel='admin_tenant_users')
        
            try:
                session.delete(user)
                session.commit()
                flash(f'Пользователь [{user.username}] успешно удален.', 'success')
                return redirect_tid('users_bp.show_users', panel='admin_tenant_users')  # Переходим на список пользователей
            except Exception as e:
                session.rollback()
                flash(f'Произошла ошибка при удалении пользователя: [{user.username}], {e}', 'danger')
                logger.error(f'Error deleting user with id={id}: {e}')
    
    return render_template('user_delete_confirm.html', user=user, modules=current_app.config['modules'])


@users_bp.route('/users/export_csv')
@login_required
@admin_required
def users_export_csv():
    """
    Обработчик для экспорта пользователей в CSV-файл.

    Returns:
        Response: Ответ сервера.
    """
    # Проверяем, если флаг ispassport установлен в запросе
    is_asterisk_hash = request.args.get('asterisk_hash', 'False') in ('t', 'true', 'True', 'TRUE')
    
    with get_session() as session:
        # Получаем всех пользователей
        users = scoped(session.query(User)).all()
        
        # Создаем строку для хранения CSV-данных
        si = StringIO()
        cw = csv.writer(si)
        
        # Заголовки столбцов
        cw.writerow(['ID', 'Имя пользователя', 'ФИО', 'Телефон', 'Пароль'])
        
        # Заполняем строки данными
        for user in users:
            cw.writerow([user.id, user.username, user.fio, user.phone, None])
        
        # Преобразуем содержимое StringIO в байты
        output = make_response(si.getvalue())
        
        # Устанавливаем заголовок Content-Disposition для скачивания файла
        output.headers["Content-Disposition"] = "attachment; filename=users.csv"
        output.headers["Content-type"] = "text/csv"
        
        return output

@users_bp.route('/users/upload_csv', methods=['GET', 'POST'])
@login_required
@admin_required
def users_upload_csv():
    """
    Обработчик для загрузки пользователей из CSV-файла.

    Returns:
        Response: Ответ сервера.
    """
    if request.method == 'POST':
        # Проверяем, есть ли файл в запросе
        if 'file' not in request.files:
            flash('Нет файла для загрузки', 'warning')
            return redirect(request.url)
        
        file = request.files['file']

        # Если пользователь не выбрал файл
        if file.filename == '':
            flash('Не выбран файл', 'warning')
            return redirect(request.url)      

        # Проверяем расширение файла
        if not file.filename.lower().endswith('.csv'):
            logger.warning(f'Загружен файл пользователей с неправильным расширением: {file.filename}')
            flash('Поддерживаются только CSV-файлы','warning')
            return redirect(request.url)

        # Получаем путь к временному файлу
        filepath = os.path.join(tempfile.gettempdir(), file.filename)
        file.save(filepath)

        logger.info(f'загружен файл пользователей: {filepath}')

        # Чтение данных из загруженного CSV-файла
        try:
            with get_session() as session:
                with open(filepath, mode='r', encoding='utf-8') as csvfile:
                    # Чтение данных из загруженного CSV-файла
                    reader = csv.reader(csvfile)
                    next(reader)  # Пропускаем первую строку (заголовки)
    
                    for row in reader:
                        # Парсим данные из каждой строки
                        try:
                            _, username, fio, phone, password = row
                        except ValueError:
                            continue  # Пропускаем строки с неверной структурой

                        # если задан пароль, то удяляем лишние пробелы
                        if password:
                            password = password.strip()

                        # Проверяем, существует ли пользователь с таким именем
                        # внутри компании
                        existing_user = scoped(
                            session.query(User)
                        ).filter(User.username == username).first()
                        if existing_user:
                            # Обновляем данные существующего пользователя
                            existing_user.fio = fio
                            existing_user.phone = phone

                            if current_user.id == existing_user.id:
                                flash('Вы не можете сменить парль у самого себя.', 'danger')
                            else:
                                # если пароль не задан оставляем прежний
                                if password:
                                    existing_user.set_password(password.strip())
                        else:
                            # Создаем нового пользователя
                            if not password:
                                logger.warning(f'Для нового пользователя не задан пароль: {username}')
                                flash(f'Для нового пользователя не задан пароль: {username}', 'danger')
                                return redirect(request.url)
                            
                            new_user = User(
                                username=username,
                                fio=fio,
                                phone=phone,
                                tenant_id=tenant_id()
                            )
                            new_user.set_password(password)

                            session.add(new_user)

                # Сохраняем изменения в базу данных
                session.commit()
                
                # Удалим все записи старше текущего времени кроме admin.
                # Удаление обязательно ограничено компанией: прежняя версия
                # чистила таблицу users целиком, то есть загрузка CSV одной
                # компанией стирала учётки всех остальных.
                tid = tenant_id()
                stale = session.query(User).filter(User.updated_at < func.now())
                if tid:
                    stale = stale.filter(User.tenant_id == tid)
                else:
                    stale = stale.filter(User.tenant_id.is_(None))

                admin_user = scoped(
                    session.query(User)
                ).filter(User.username == current_app.config['MANAGER_USER']).first()
                if admin_user:
                    stale.filter(User.id != admin_user.id).delete()
                else:
                    # если не найден админ то удаляем пользователей компании
                    stale.delete()
                
                session.commit()

            flash('Данные успешно загружены!', 'success')
            return redirect_tid('users_bp.show_users', panel='admin_tenant_users')

        except Exception as e:
            flash(f'Ошибка при обработке файла: {e}', 'danger')
            logger.error(f'Ошибка при обработке файла: {e}')
            return redirect(request.url)

        finally:
            # Удаляем файл после обработки
            os.remove(filepath)

    else:
        return render_template('users_upload_file.html')
