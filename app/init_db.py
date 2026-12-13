from . import models  # noqa: F401  确保模型注册到 Base.metadata
from .db import Base, engine


def main():
    Base.metadata.create_all(engine)
    print("tables created:", sorted(Base.metadata.tables))


if __name__ == "__main__":
    main()
