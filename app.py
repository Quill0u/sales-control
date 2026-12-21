import calendar
import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import (Flask, Response, flash, redirect, render_template,
                   request, url_for)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import func

app = Flask(__name__)
app.config['SECRET_KEY'] = 'dev-secret-key-change-me'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///sales.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

csrf = CSRFProtect(app)
db = SQLAlchemy(app)

PER_PAGE = 10
MONTH_PATTERN = re.compile(r'^\d{4}-\d{2}$')
MONEY_LIMIT = Decimal('9999999999.99')


# ---------------- модели ----------------

class Manager(db.Model):
    __tablename__ = 'managers'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    email = db.Column(db.String(120))

    plans = db.relationship('Plan', backref='manager', lazy=True)
    sales = db.relationship('Sale', backref='manager', lazy=True)


class Plan(db.Model):
    __tablename__ = 'plans'
    __table_args__ = (db.UniqueConstraint('manager_id', 'month',
                                          name='uq_plan_manager_month'),)

    id = db.Column(db.Integer, primary_key=True)
    manager_id = db.Column(db.Integer, db.ForeignKey('managers.id'), nullable=False)
    month = db.Column(db.String(7), nullable=False)          # 'YYYY-MM'
    amount = db.Column(db.Numeric(12, 2), nullable=False)


class Sale(db.Model):
    __tablename__ = 'sales'

    id = db.Column(db.Integer, primary_key=True)
    manager_id = db.Column(db.Integer, db.ForeignKey('managers.id'), nullable=False)
    sale_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    comment = db.Column(db.String(200))


# ---------------- форматирование ----------------

def fmt_money(value):
    if value is None:
        return '—'
    d = Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return f'{d:,}'.replace(',', ' ').replace('.', ',')


def fmt_percent(value):
    if value is None:
        return '—'
    return f'{value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)}%'


app.jinja_env.filters['money'] = fmt_money
app.jinja_env.filters['percent'] = fmt_percent
app.jinja_env.filters['format_currency'] = fmt_money   # то же самое, другое имя


# ---------------- парсинг ввода ----------------

def parse_money(raw):
    if raw is None:
        return None
    s = raw.strip().replace(' ', '').replace('\u00a0', '').replace(',', '.')
    if not s or not re.fullmatch(r'\d{1,10}(\.\d{1,2})?', s):
        return None
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    if value <= 0 or value > MONEY_LIMIT:
        return None
    return value


def parse_date_str(raw):
    for fmt in ('%Y-%m-%d', '%d.%m.%Y'):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    return None


def parse_month(raw):
    if not raw or not MONTH_PATTERN.match(raw):
        return None
    if not 1 <= int(raw[5:7]) <= 12:
        return None
    return raw


def month_bounds(month):
    y, m = int(month[:4]), int(month[5:7])
    last_day = calendar.monthrange(y, m)[1]
    return date(y, m, 1), date(y, m, last_day), last_day


def csv_safe(value):
    """Нейтрализация формул Excel: = + - @ в начале ячейки."""
    s = str(value)
    if s[:1] in ('=', '+', '-', '@'):
        s = "'" + s
    return s


# ---------------- маршруты ----------------

@app.route('/')
def index():
    return redirect(url_for('control'))


@app.route('/control')
def control():
    month_raw = request.args.get('month', '')
    analysis_raw = request.args.get('analysis_date', '')
    manager_id = request.args.get('manager_id', type=int)

    analysis_date = None
    if analysis_raw:
        analysis_date = parse_date_str(analysis_raw)
        if analysis_date is None:
            flash('Дата анализа должна быть в формате ГГГГ-ММ-ДД')

    if analysis_date is None:
        month = parse_month(month_raw)
        if month_raw and month is None:
            flash('Месяц должен быть в формате ГГГГ-ММ')
        if month:
            _, month_end, _ = month_bounds(month)
            analysis_date = min(month_end, date.today())
        else:
            analysis_date = date.today()

    month = analysis_date.strftime('%Y-%m')
    month_start, month_end, days_in_month = month_bounds(month)
    month_done = analysis_date >= month_end

    query = Manager.query
    if manager_id:
        query = query.filter(Manager.id == manager_id)
    managers = query.order_by(Manager.name).all()

    rows = []
    total_plan = Decimal('0')
    total_fact = Decimal('0')

    for m in managers:
        plan = Plan.query.filter_by(manager_id=m.id, month=month).first()
        plan_amount = Decimal(str(plan.amount)) if plan else None

        fact_raw = db.session.query(
            func.coalesce(func.sum(Sale.amount), 0)
        ).filter(
            Sale.manager_id == m.id,
            Sale.sale_date >= month_start,
            Sale.sale_date <= analysis_date,
        ).scalar()
        fact = Decimal(str(fact_raw)).quantize(Decimal('0.01'))

        if plan_amount is not None and plan_amount > 0:
            percent = (fact / plan_amount * 100).quantize(Decimal('0.1'),
                                                          rounding=ROUND_HALF_UP)
            total_plan += plan_amount
            total_fact += fact
        else:
            percent = None

        if month_done or fact == 0:
            forecast = fact
        else:
            forecast = (fact / analysis_date.day * days_in_month).quantize(
                Decimal('0.01'), rounding=ROUND_HALF_UP)

        rows.append({
            'manager': m,
            'plan': plan_amount,
            'fact': fact,
            'percent': percent,
            'forecast': forecast,
            'month_done': month_done,
        })

    overall_percent = None
    if total_plan > 0:
        overall_percent = (total_fact / total_plan * 100).quantize(
            Decimal('0.1'), rounding=ROUND_HALF_UP)

    months = sorted({p.month for p in Plan.query.with_entities(Plan.month)} |
                    {date.today().strftime('%Y-%m')}, reverse=True)

    return render_template(
        'control.html',
        rows=rows,
        month=month,
        current_filter=month,
        analysis_date=analysis_date,
        analysis_date_iso=analysis_date.isoformat(),
        months=months,
        managers=Manager.query.order_by(Manager.name).all(),
        selected_manager_id=manager_id,
        overall_percent=overall_percent,
        total_plan=total_plan,
        total_fact=total_fact,
        month_done=month_done,
    )


@app.route('/managers')
def managers_list():
    return render_template(
        'managers.html',
        managers=Manager.query.order_by(Manager.name).all(),
    )


@app.route('/managers/add', methods=['POST'])
def managers_add():
    name = (request.form.get('name') or '').strip()
    email = (request.form.get('email') or '').strip()

    if not name:
        flash('Введите имя менеджера')
        return redirect(url_for('managers_list'))
    if email and '@' not in email:
        flash('Email должен содержать символ @')
        return redirect(url_for('managers_list'))
    if Manager.query.filter_by(name=name).first():
        flash('Менеджер с таким именем уже есть')
        return redirect(url_for('managers_list'))

    db.session.add(Manager(name=name, email=email or None))
    db.session.commit()
    flash('Менеджер добавлен')
    return redirect(url_for('managers_list'))


@app.route('/managers/<int:manager_id>/delete', methods=['POST'])
def managers_delete(manager_id):
    manager = db.session.get(Manager, manager_id)
    if manager is None:
        flash('Менеджер не найден')
        return redirect(url_for('managers_list'))

    has_data = Plan.query.filter_by(manager_id=manager_id).first() or \
               Sale.query.filter_by(manager_id=manager_id).first()
    if has_data:
        flash('Нельзя удалить менеджера: у него есть планы или продажи')
        return redirect(url_for('managers_list'))

    db.session.delete(manager)
    db.session.commit()
    flash('Менеджер удалён')
    return redirect(url_for('managers_list'))


@app.route('/plans')
def plans_list():
    plans = Plan.query.join(Manager).order_by(
        Plan.month.desc(), Manager.name).all()
    return render_template(
        'plans.html',
        plans=plans,
        managers=Manager.query.order_by(Manager.name).all(),
    )


@app.route('/plans/add', methods=['POST'])
def plans_add():
    manager_id = request.form.get('manager_id', type=int)
    month = parse_month((request.form.get('month') or '').strip())
    amount = parse_money(request.form.get('amount'))

    manager = db.session.get(Manager, manager_id) if manager_id else None
    if manager is None:
        flash('Выберите менеджера')
        return redirect(url_for('plans_list'))
    if month is None:
        flash('Месяц должен быть в формате ГГГГ-ММ')
        return redirect(url_for('plans_list'))
    if amount is None:
        flash('Сумма должна быть положительным числом с точностью до копеек')
        return redirect(url_for('plans_list'))
    if Plan.query.filter_by(manager_id=manager_id, month=month).first():
        flash('План на этот месяц у менеджера уже есть')
        return redirect(url_for('plans_list'))

    db.session.add(Plan(manager_id=manager_id, month=month, amount=amount))
    db.session.commit()
    flash('План сохранён')
    return redirect(url_for('plans_list'))


@app.route('/plans/<int:plan_id>/edit', methods=['POST'])
def plans_edit(plan_id):
    plan = db.session.get(Plan, plan_id)
    if plan is None:
        flash('План не найден')
        return redirect(url_for('plans_list'))

    month = parse_month((request.form.get('month') or '').strip())
    amount = parse_money(request.form.get('amount'))

    if month is None:
        flash('Месяц должен быть в формате ГГГГ-ММ')
        return redirect(url_for('plans_list'))
    if amount is None:
        flash('Сумма должна быть положительным числом с точностью до копеек')
        return redirect(url_for('plans_list'))
    other = Plan.query.filter(Plan.manager_id == plan.manager_id,
                              Plan.month == month,
                              Plan.id != plan.id).first()
    if other:
        flash('План на этот месяц у менеджера уже есть')
        return redirect(url_for('plans_list'))

    plan.month = month
    plan.amount = amount
    db.session.commit()
    flash('План обновлён')
    return redirect(url_for('plans_list'))


@app.route('/sales')
def sales_list():
    page = request.args.get('page', 1, type=int)
    manager_id = request.args.get('manager_id', type=int)

    query = Sale.query
    if manager_id:
        query = query.filter(Sale.manager_id == manager_id)

    pagination = query.order_by(Sale.sale_date.desc(), Sale.id.desc()).paginate(
        page=page, per_page=PER_PAGE, error_out=False)

    return render_template(
        'sales.html',
        sales=pagination.items,
        managers=Manager.query.order_by(Manager.name).all(),
        page=pagination.page,
        total_pages=pagination.pages,
        selected_manager_id=manager_id,
    )


@app.route('/sales/add', methods=['POST'])
def sales_add():
    manager_id = request.form.get('manager_id', type=int)
    name = (request.form.get('manager_name') or '').strip()
    amount = parse_money(request.form.get('amount'))
    comment = (request.form.get('comment') or '').strip()[:200]

    sale_date = parse_date_str((request.form.get('sale_date') or '').strip())
    if sale_date is None:
        flash('Дата должна быть в формате ГГГГ-ММ-ДД')
        return redirect(url_for('sales_list'))

    manager = db.session.get(Manager, manager_id) if manager_id else None
    if manager is None and name:
        manager = Manager.query.filter_by(name=name).first()
    if manager is None:
        flash('Выберите менеджера из списка')
        return redirect(url_for('sales_list'))

    if amount is None:
        flash('Сумма должна быть положительным числом с точностью до копеек')
        return redirect(url_for('sales_list'))

    db.session.add(Sale(manager_id=manager.id, sale_date=sale_date,
                        amount=amount, comment=comment or None))
    db.session.commit()
    flash('Продажа добавлена')
    return redirect(url_for('sales_list'))


@app.route('/export.csv')
def export_csv():
    month = parse_month(request.args.get('month', '')) or date.today().strftime('%Y-%m')
    month_start, month_end, days_in_month = month_bounds(month)
    analysis_date = min(month_end, date.today())

    output = io.StringIO()
    writer = csv.writer(output, delimiter=';', quoting=csv.QUOTE_ALL, lineterminator='\r\n')
    writer.writerow(['Менеджер', 'Месяц', 'План', 'Факт',
                     'Выполнение, %', 'Прогноз'])

    for m in Manager.query.order_by(Manager.name).all():
        plan = Plan.query.filter_by(manager_id=m.id, month=month).first()
        plan_amount = Decimal(str(plan.amount)) if plan else None
        fact_raw = db.session.query(
            func.coalesce(func.sum(Sale.amount), 0)
        ).filter(Sale.manager_id == m.id,
                 Sale.sale_date >= month_start,
                 Sale.sale_date <= analysis_date).scalar()
        fact = Decimal(str(fact_raw)).quantize(Decimal('0.01'))

        if plan_amount is not None and plan_amount > 0:
            percent = fmt_percent(
                (fact / plan_amount * 100).quantize(Decimal('0.1'),
                                                    rounding=ROUND_HALF_UP))
        else:
            percent = '—'
        if analysis_date >= month_end or fact == 0:
            forecast = fact
        else:
            forecast = (fact / analysis_date.day * days_in_month).quantize(
                Decimal('0.01'), rounding=ROUND_HALF_UP)

        writer.writerow([
            csv_safe(m.name), month,
            f'{plan_amount:.2f}' if plan_amount is not None else '',
            f'{fact:.2f}', percent, f'{forecast:.2f}',
        ])

    return Response(
        output.getvalue().encode('utf-8-sig'),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=plan_fact.csv'},
    )


# ---------------- демо-данные ----------------

@app.cli.command('seed-demo')
def seed_demo():
    """Наполняет базу демонстрационными данными. Повторный запуск не создаёт дублей."""
    if Manager.query.count() > 0:
        print('Демо-данные уже загружены, пропуск.')
        return

    names = [('Иван Петров', 'ivan@example.com'),
             ('Мария Смирнова', 'maria@example.com'),
             ('Олег Кузнецов', 'oleg@example.com'),
             ('Анна Волкова', 'anna@example.com')]
    managers = [Manager(name=n, email=e) for n, e in names]
    db.session.add_all(managers)
    db.session.commit()

    months = ['2026-10', '2026-11', '2026-12']
    for i, m in enumerate(managers):
        for month in (months if i < 3 else months[:2]):
            db.session.add(Plan(manager_id=m.id, month=month,
                                amount=Decimal(80000 + i * 10000)))

    for i in range(40):
        m = managers[i % 4]
        month = months[i % 3]
        day = (i * 3) % 20 + 1
        amount = Decimal((i % 7 + 2) * 5000)
        comment = 'Учебная продажа' if i % 3 == 0 else None
        db.session.add(Sale(manager_id=m.id,
                            sale_date=date(2026, int(month[5:7]), day),
                            amount=amount, comment=comment))
    db.session.commit()
    print('Демо-данные загружены: 4 менеджера, 11 планов, 40 продаж.')


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)
