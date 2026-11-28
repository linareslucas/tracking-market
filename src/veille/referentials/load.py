"""Load the CSV referentials into the database (idempotent: replace contents)."""

from sqlalchemy import Engine, delete, insert
from sqlalchemy.orm import Session

from veille.models import CpvCode, Department, NutsCode, Region
from veille.referentials import _read, cpv_codes, cpv_level, nuts_codes


def load_referentials(engine: Engine) -> dict[str, int]:
    cpv = [
        {
            "code": c.code,
            "parent_code": c.parent,
            "division": c.division,
            "level": cpv_level(c.code),
            "label_fr": c.label_fr,
            "label_en": c.label_en,
        }
        for c in cpv_codes().values()
    ]
    nuts = [
        {
            "code": n.code,
            "parent_code": n.parent,
            "label": n.label,
            "level": n.level,
            "department_code": n.department,
        }
        for n in nuts_codes().values()
    ]
    regions = _read("regions.csv")
    deps = [
        {"code": d["code"], "name": d["name"], "region_code": d["region_code"]}
        for d in _read("departments.csv")
    ]
    with Session(engine) as s:
        for model in (Department, Region, NutsCode, CpvCode):
            s.execute(delete(model))
        s.execute(insert(CpvCode), cpv)
        s.execute(insert(NutsCode), nuts)
        s.execute(insert(Region), regions)
        s.execute(insert(Department), deps)
        s.commit()
    return {"cpv": len(cpv), "nuts": len(nuts), "regions": len(regions), "departments": len(deps)}
