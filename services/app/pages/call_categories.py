
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import login_required
from models.model import get_db, CallCategory
from pages.auth import admin_required

categories_bp = Blueprint('categories_bp', __name__, template_folder='../templates/call_categories')

def get_session():
    return next(get_db())

@categories_bp.route('/call_categories', methods=['GET', 'POST'])
@login_required
@admin_required
def call_categories():
    """
    Обработчик для отображения и добавления категорий вызовов.

    Returns:
    Response: Ответ сервера.
    """
    with get_session() as session:
        categories = session.query(CallCategory).all()

        if request.method == 'POST':
            # Обработка формы для добавления новой категории
            name = request.form.get('name')

            # Проверка наличия имени категории
            if not name:
                flash('Имя категории не может быть пустым.', 'danger')
                return redirect(url_for('categories_bp.call_categories'))
            
            # Проверка, что категория с таким именем не существует
            existing_category = session.query(CallCategory).filter(CallCategory.name==name).first()
            
            if existing_category:
                flash(f'Категория [{name}] уже существует.', 'danger')
                return redirect(url_for('categories_bp.call_categories'))
        
            # Создание новой категории вызова
            new_category = CallCategory(name=name)
            session.add(new_category)
            session.commit()
            
            flash(f'Категория [{name}] успешно добавлена!', 'success')
            return redirect(url_for('categories_bp.call_categories'))

    return render_template('call_categories.html', categories = categories, modules = current_app.config['modules'])


@categories_bp.route('/call_categories/edit/<int:id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_call_category(id):
    """
    Обработчик для редактирования категории вызова.

    Args:
        id (int): Идентификатор категории вызова, которую нужно редактировать.

    Returns:
        Response: Ответ сервера.
    """
    # Весь обработчик — внутри одной сессии. Раньше with закрывался сразу после
    # поиска категории, а изменение и commit происходили уже снаружи. Session.close()
    # выбрасывает объекты из сессии: category становился detached, commit не
    # сохранял ничего, а экран показывал «успешно отредактировано» и новое имя —
    # оно жило только в памяти процесса. Проверено живьём: правка id=4 до БД не
    # дошла. Молчаливая потеря данных хуже 500 — её никто не замечает.

    with get_session() as session:
        category = session.get(CallCategory, id)
        if not category:
            flash('Категория не найдена.', 'danger')
            return redirect(url_for('categories_bp.call_categories'))

        if request.method == 'POST':
            # Обработка формы для редактирования категории
            newid = int(request.form.get('newid', 0))
            name = request.form.get('name')
        
            # Проверка наличия идентификатора категории
            if not newid:
                flash('Идентификатор категории не может быть пустым.', 'danger')
                return redirect(url_for('categories_bp.edit_call_category', id=id))
        
            if id != newid:
                # Проверка наличия дубликтов категории с таким же id
                existing_category = session.get(CallCategory, newid)
            
                if existing_category:
                    flash(f'Категория [{existing_category.name}] уже существует с таким id [{newid}].', 'danger')
                    return redirect(url_for('categories_bp.edit_call_category', id=id))
            
            # Проверка наличия имени категории
            if not name:
                flash('Имя категории не может быть пустым.', 'danger')
                return redirect(url_for('categories_bp.edit_call_category', id=id))

            if id == newid:
                # Проверка наличия дубликтов категории с таким же именем
                existing_category = session.query(CallCategory).filter(CallCategory.name==name).first()           
                if existing_category and existing_category.id != id:
                    flash(f'Категория [{name}] уже существует.', 'danger')
                    return redirect(url_for('categories_bp.edit_call_category', id=id))
       
            category.id = newid
            category.name = name
            session.commit()
        
            flash(f'Категория [{category.name}] успешно отредактирована!', 'success')
            return redirect(url_for('categories_bp.call_categories'))

        return render_template('edit_call_category.html', category = category, modules = current_app.config['modules'])


@categories_bp.route('/call_categories/delete/<int:id>', methods=['GET'])
@login_required
@admin_required
def delete_call_category_confirmation(id):
    """
    Обработчик для отображения страницы подтверждения удаления категории вызова.

    Args:
        id (int): Идентификатор категории вызова, которую нужно удалить.

    Returns:
        Response: Ответ сервера.
    """
    with get_session() as session:
            category = session.get(CallCategory, id)            
            if not category:
                return 404
    
    return render_template('delete_confirmation.html', category=category, modules = current_app.config['modules'])



@categories_bp.route('/call_categories/delete/<int:id>', methods=['POST'])
@login_required
@admin_required
def delete_call_category(id):
    """
    Обработчик для удаления категории вызова.

    Args:
       id (int): Идентификатор категории вызова, которую нужно удалить.

    Returns:
       Response: Ответ сервера.
    """
    with get_session() as session:
        category = session.get(CallCategory, id)        
        if not category:
            return 404
        
        session.delete(category)
        session.commit()
        flash(f'Категория [{category.name}] успешно удалена!', 'success')
   
    return redirect(url_for('categories_bp.call_categories'))
