# path: database.py
import os
from pathlib import Path
from sqlalchemy import Column, Date, Float, ForeignKey, Integer, String, Text, create_engine, text
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

BASE_DIR = Path(__file__).resolve().parent
_env_db = os.environ.get("ASSET_MANAGER_DB_PATH")
DB_PATH = Path(_env_db) if _env_db else BASE_DIR / "data" / "business.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Batch(Base):
    __tablename__ = "batches"
    id = Column(Integer, primary_key=True, autoincrement=True)
    description = Column(String)
    supplier_name = Column(String)
    date = Column(Date)
    items = relationship("Inventory", back_populates="batch")


class Inventory(Base):
    __tablename__ = "inventory"
    inventory_id = Column(Integer, primary_key=True, index=True)
    batch_id = Column(Integer, ForeignKey("batches.id"))
    lot_item_id = Column(Integer, nullable=True)
    brand = Column(String)
    model = Column(String)
    serial = Column(String, unique=True)
    specs = Column(Text, nullable=True)
    custody = Column(String, nullable=True)
    notes = Column(Text, nullable=True)
    description_for_ecommerce = Column(String, nullable=True)
    purchase_price = Column(Float)
    total_expenses = Column(Float, default=0.0)
    intended_profit = Column(String)
    selling_price = Column(Float, nullable=True)
    status = Column(String, default="In-Stock")

    # Links item to a specific sale
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=True)
    batch = relationship("Batch", back_populates="items")
    sale_record = relationship("Sale", back_populates="items")
    inspection_logs = relationship(
        "InspectionLog",
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="InspectionLog.id.desc()",
    )


class InspectionLog(Base):
    __tablename__ = "inspection_logs"
    id = Column(Integer, primary_key=True, index=True)
    inventory_id = Column(Integer, ForeignKey("inventory.inventory_id"), nullable=False)
    log_date = Column(String, nullable=False)
    test_area = Column(String, nullable=False)
    comments = Column(Text, nullable=False)

    item = relationship("Inventory", back_populates="inspection_logs")


class Customer(Base):
    __tablename__ = "customers"
    id = Column(Integer, primary_key=True, index=True)
    vcard = Column(Text, nullable=False)
    sales = relationship("Sale", back_populates="customer")

    @property
    def name(self) -> str:
        for line in (self.vcard or "").splitlines():
            if line.startswith("FN:"):
                return line[3:].strip()
        return "Unknown"

    @property
    def phone(self) -> str:
        for line in (self.vcard or "").splitlines():
            if line.startswith("TEL"):
                parts = line.split(":", 1)
                if len(parts) == 2:
                    return parts[1].strip()
        return ""

    @property
    def email(self) -> str:
        for line in (self.vcard or "").splitlines():
            if line.startswith("EMAIL"):
                parts = line.split(":", 1)
                if len(parts) == 2:
                    return parts[1].strip()
        return ""


class Sale(Base):
    __tablename__ = "sales"
    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id"))
    sale_date = Column(Date)
    service_description = Column(String, nullable=True)  # For repair/diagnostics/service revenue
    total_amount = Column(Float)
    amount_paid = Column(
        Float, default=0.0
    )  # Keeps current total for quick dashboard math

    customer = relationship("Customer", back_populates="sales")
    items = relationship("Inventory", back_populates="sale_record")
    # New relationship to track every installment
    payments = relationship("PaymentLog", back_populates="sale")


class PaymentLog(Base):
    __tablename__ = "payment_logs"
    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"))
    amount_received = Column(Float)
    payment_date = Column(Date)
    note = Column(String, nullable=True)  # e.g., "GPay", "Cash", "Cheque"

    sale = relationship("Sale", back_populates="payments")


class Asset(Base):
    __tablename__ = "assets"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    cost = Column(Float)
    purchase_date = Column(Date)


Base.metadata.create_all(bind=engine)

# Auto-migrate columns if table already exists
with engine.connect() as _conn:
    for sql in [
        "ALTER TABLE customers ADD COLUMN vcard TEXT",
        "ALTER TABLE sales ADD COLUMN service_description VARCHAR",
        "ALTER TABLE inventory ADD COLUMN lot_item_id INTEGER",
        "ALTER TABLE inventory ADD COLUMN specs TEXT",
        "ALTER TABLE inventory ADD COLUMN custody VARCHAR",
        "ALTER TABLE inventory ADD COLUMN notes TEXT",
    ]:
        try:
            _conn.execute(text(sql))
            _conn.commit()
        except Exception:
            pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
