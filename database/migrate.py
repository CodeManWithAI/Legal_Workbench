from alembic import command
from alembic.config import Config
from caseaxis.runtime import ROOT, database


def migrate(name="caseaxis", target="v11_parsing"):
    config = Config()
    config.set_main_option("script_location", str(ROOT / "database/migrations"))
    engine = database(name, admin=True)
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        if target == "base":
            if not name.startswith("caseaxis_test_"):
                raise ValueError("只允许回退隔离测试库")
            command.downgrade(config, target)
        else:
            command.upgrade(config, target)
    engine.dispose()


if __name__ == "__main__":
    migrate()
    print("迁移已就绪")
