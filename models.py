from decimal import Decimal

from db import db


class Manager(db.Model):
    __tablename__ = 'managers'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    activity = db.Column(db.String(50), nullable=True)

    plans = db.relationship('Plan', backref='manager_ref',
                            lazy=True, cascade='all, delete-orphan')
    sales = db.relationship('Sale', backref='manager_ref',
                            lazy=True, cascade='all, delete-orphan')

    def __repr__(self):
        return f'<Manager {self.name}>'


class Plan(db.Model):
    __tablename__ = 'plans'

    id = db.Column(db.Integer, primary_key=True)
    manager_id = db.Column(db.Integer, db.ForeignKey('managers.id'),
                           nullable=False)
    month = db.Column(db.String(7), nullable=False)          # формат ГГГГ-ММ
    amount = db.Column(db.Numeric(12, 2), nullable=False)

    def __repr__(self):
        return f'<Plan {self.manager_id} {self.month}>'


class Sale(db.Model):
    __tablename__ = 'sales'

    id = db.Column(db.Integer, primary_key=True)
    manager_id = db.Column(db.Integer, db.ForeignKey('managers.id'),
                           nullable=False)
    sale_date = db.Column(db.String(10), nullable=False)     # формат ГГГГ-ММ-ДД
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    note = db.Column(db.String(255), nullable=True)

    def __repr__(self):
        return f'<Sale {self.manager_id} {self.sale_date}>'
