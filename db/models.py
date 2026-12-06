import datetime
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, create_engine, event, text
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()

class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True)
    username = Column(String(50), nullable=False, unique=True)
    
    strategies = relationship("Strategy", back_populates="author")

class Asset(Base):
    __tablename__ = 'assets'
    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, unique=True) # e.g. BTC/USDT

    market_data = relationship("MarketData", back_populates="asset")
    backtests = relationship("Backtest", back_populates="asset")

class MarketData(Base):
    __tablename__ = 'market_data'
    id = Column(Integer, primary_key=True)
    asset_id = Column(Integer, ForeignKey('assets.id'))
    timestamp = Column(DateTime, nullable=False)
    open = Column(Float)
    high = Column(Float)
    low = Column(Float)
    close = Column(Float)
    volume = Column(Float)

    asset = relationship("Asset", back_populates="market_data")

class Strategy(Base):
    __tablename__ = 'strategies'
    id = Column(Integer, primary_key=True)
    author_id = Column(Integer, ForeignKey('users.id'))
    name = Column(String(100), nullable=False)
    description = Column(String(255))
    parameters_json = Column(String) # Stores default params

    author = relationship("User", back_populates="strategies")
    backtests = relationship("Backtest", back_populates="strategy")

class Backtest(Base):
    __tablename__ = 'backtests'
    id = Column(Integer, primary_key=True)
    strategy_id = Column(Integer, ForeignKey('strategies.id'), nullable=True)
    asset_id = Column(Integer, ForeignKey('assets.id'), nullable=True)
    strategy_name = Column(String(100), nullable=True)  # Trazabilidad sin FK
    ticker = Column(String(20), nullable=True)
    run_date = Column(DateTime, default=datetime.datetime.utcnow)
    initial_capital = Column(Float)
    final_balance = Column(Float)
    run_config_json = Column(Text, nullable=True)

    strategy = relationship("Strategy", back_populates="backtests")
    asset = relationship("Asset", back_populates="backtests")
    trades = relationship("Trade", back_populates="backtest", cascade="all, delete-orphan")
    performance = relationship("PerformanceMetrics", back_populates="backtest", uselist=False, cascade="all, delete-orphan")

class Trade(Base):
    __tablename__ = 'trades'
    id = Column(Integer, primary_key=True)
    backtest_id = Column(Integer, ForeignKey('backtests.id'))
    trade_type = Column(String(10)) # LONG, SHORT
    entry_time = Column(DateTime)
    exit_time = Column(DateTime)
    entry_price = Column(Float)
    exit_price = Column(Float)
    pnl = Column(Float) # Profit and loss
    
    backtest = relationship("Backtest", back_populates="trades")

class PerformanceMetrics(Base):
    __tablename__ = 'performance_metrics'
    id = Column(Integer, primary_key=True)
    backtest_id = Column(Integer, ForeignKey('backtests.id'), unique=True)
    sharpe_ratio = Column(Float)
    max_drawdown = Column(Float, nullable=False)
    total_return = Column(Float)
    annualized_return = Column(Float)
    win_rate = Column(Float, nullable=False)
    
    # Paths to massive data files (UC5 Optimization)
    equity_curve_path = Column(String, nullable=True)
    trade_log_path = Column(String, nullable=True)

    backtest = relationship("Backtest", back_populates="performance")

def setup_database(db_url="sqlite:///trl_database.db"):
    connect_args = {"check_same_thread": False, "timeout": 15} if str(db_url).startswith("sqlite") else {}
    engine = create_engine(db_url, connect_args=connect_args)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA synchronous=NORMAL;")
                cursor.execute("PRAGMA busy_timeout=5000;")
            finally:
                cursor.close()
    Base.metadata.create_all(engine)
    if engine.dialect.name == "sqlite":
        with engine.begin() as conn:
            rows = conn.execute(text("PRAGMA table_info(backtests)")).fetchall()
            col_names = [r[1] for r in rows]
            if "run_config_json" not in col_names:
                conn.execute(text("ALTER TABLE backtests ADD COLUMN run_config_json TEXT"))
            if "ticker" not in col_names:
                conn.execute(text("ALTER TABLE backtests ADD COLUMN ticker VARCHAR(20)"))
    return engine
