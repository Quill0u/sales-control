import pytest
from datetime import date
from app import app, db, Manager, Plan, Sale


@pytest.fixture
def client():
    app.config['TESTING'] = True
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    app.config['WTF_CSRF_ENABLED'] = False
    # подменяем csrf_token, чтобы шаблоны рендерились без CSRF
    app.jinja_env.globals['csrf_token'] = lambda: 'test-token'
    with app.test_client() as client:
        with app.app_context():
            db.create_all()
            db.session.add(Manager(name='Тестовый Т.Т.', email='test@example.com'))
            db.session.commit()
        yield client
        with app.app_context():
            db.drop_all()
            db.session.remove()


def test_control_page_renders(client):
    resp = client.get('/control')
    assert resp.status_code == 200
    assert 'Контроль выполнения планов'.encode('utf-8') in resp.data


def test_add_manager_success(client):
    resp = client.post('/managers/add', data={
        'name': 'Новый Менеджер',
        'email': 'new@example.com'
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert 'Менеджер добавлен'.encode('utf-8') in resp.data
    assert Manager.query.filter_by(name='Новый Менеджер').first() is not None


def test_add_sale_invalid_date(client):
    resp = client.post('/sales/add', data={
        'manager_name': 'Тестовый Т.Т.',
        'sale_date': 'не-дата',
        'amount': '1000'
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert 'Дата должна быть в формате'.encode('utf-8') in resp.data
    with app.app_context():
        assert Sale.query.count() == 0


def test_plan_fact_with_analysis_date(client):
    """Факт учитывает только продажи не позднее даты анализа."""
    with app.app_context():
        m = Manager.query.filter_by(name='Тестовый Т.Т.').first()
        db.session.add(Plan(manager_id=m.id, month='2026-12', amount=100000))
        db.session.add(Sale(manager_id=m.id, sale_date=date(2026, 12, 10), amount=60000))
        db.session.add(Sale(manager_id=m.id, sale_date=date(2026, 12, 20), amount=50000))
        db.session.commit()

    # дата анализа 15.12: учитывается только продажа от 10.12
    resp = client.get('/control?analysis_date=2026-12-15')
    assert resp.status_code == 200
    assert '60 000,00'.encode('utf-8') in resp.data
