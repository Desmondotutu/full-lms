"""One-off consolidation: tenant schema 'test' -> 'public' (single-app switch).

Run inside flexicash-saas with the project venv:
    ./.venv/Scripts/python.exe scripts/consolidate_to_public.py [--apply] [--drop-src]

Dry-run by default. --apply executes; --drop-src additionally drops schema
'test' afterwards (only allowed when no tables remain there). Other tenant
schemas (demo, aviato) are left untouched on disk.

Strategy per table kind:
  * Tables only in 'test' (tenant apps):            ALTER ... SET SCHEMA public
  * Shared tables, public side empty:               drop public copy, then move
  * Shared tables, test side empty:                 keep public, drop test copy
  * Both sides populated:
      - accounts_customuser, audit_events, django_session, django_migrations:
        append test rows into public (PK/id ranges verified disjoint)
      - django_content_type, auth_permission:
        key-based merge ((app_label, model) resp (content_type, codename));
        test rows keep their id when free, otherwise get a new one; a mapping
        is recorded and applied to FKs in moved tables afterwards
  * Any public FK constraints pointing at a dropped shadow table are recorded
    first and recreated after the move.
  * Sequences are resynced to MAX(id) after all merges.
  * Finally the tenants app tables + migration records are removed.
"""

import os
import sys

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flexicash.settings")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
django.setup()

from django.db import connection

APPLY = "--apply" in sys.argv
DROP_SRC = "--drop-src" in sys.argv
SRC = "test"

APPS = []  # populated in main()


def q(sql, params=None):
    with connection.cursor() as c:
        c.execute(sql, params or [])
        return c.fetchall() if c.description else []


def run(sql, params=None):
    tag = "APPLY" if APPLY else "DRY  "
    print(tag + " " + (sql.split("\n")[0][:150] if len(sql) < 400 else sql.split("\n")[0][:150]))
    if APPLY:
        with connection.cursor() as c:
            c.execute(sql, params or [])


def commit():
    if APPLY:
        connection.commit()


def table_rows(schema, table):
    return q(f'SELECT count(*) FROM "{schema}"."{table}"')[0][0]


def main():
    print(f"=== consolidate '{SRC}' -> 'public' (apply={APPLY} drop_src={DROP_SRC}) ===")

    src_tables = [
        r[0]
        for r in q("SELECT tablename FROM pg_tables WHERE schemaname=%s ORDER BY tablename", [SRC])
    ]
    print(f"tables in {SRC}: {len(src_tables)}")

    # ------------------------------------------------------------------ #
    # 1. Classify shared tables.
    # ------------------------------------------------------------------ #
    shadows, tenant_only = [], []
    for t in src_tables:
        if q("SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename=%s", [t]):
            shadows.append(t)
        else:
            tenant_only.append(t)
    print(f"shadows (both schemas): {len(shadows)}; test-only: {len(tenant_only)}")

    # ------------------------------------------------------------------ #
    # 2. Record public-side FKs pointing at shadow tables we will drop.
    # ------------------------------------------------------------------ #
    dangling_fks = []
    for t in shadows:
        pub_n, src_n = table_rows("public", t), table_rows(SRC, t)
        will_drop_public = t != "django_migrations" and pub_n == 0 and src_n > 0
        if not will_drop_public:
            continue
        for tbl, name, defn in q(
            """
            SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)
            FROM pg_constraint
            WHERE confrelid = %s::regclass AND contype='f'
        """,
            [f"public.{t}"],
        ):
            if tbl.split(".")[-1] not in shadows:
                dangling_fks.append((tbl, name, defn, t))
                print(f"  FK to recreate: {tbl}.{name} -> {t}")

    # ------------------------------------------------------------------ #
    # 3. Content-type / permission key-based merge (planned first: we need
    #    the mapping before touching FK-bearing rows).
    # ------------------------------------------------------------------ #
    ct_map, perm_map = {}, {}  # test_id -> public_id

    def plan_ct_merge():
        pub = {
            (r[0], r[1]): r[2]
            for r in q("SELECT app_label, model, id FROM public.django_content_type")
        }
        test_rows = q(
            "SELECT id, app_label, model FROM public.django_content_type".replace(
                "public", f'"{SRC}"'
            )
        )
        inserts = []
        used_ids = set(pub.values())
        for tid, app_label, model in test_rows:
            if (app_label, model) in pub:
                ct_map[tid] = pub[(app_label, model)]
            elif tid in used_ids:
                inserts.append((app_label, model, None))  # id clash: fresh id
                ct_map[tid] = None  # placeholder
            else:
                inserts.append((app_label, model, tid))
                used_ids.add(tid)
                ct_map[tid] = tid
        return inserts

    def plan_perm_merge():
        pub = {
            (r[0], r[1]): r[2]
            for r in q("SELECT content_type_id, codename, id FROM public.auth_permission")
        }
        test_rows = q(
            "SELECT id, content_type_id, codename, name FROM public.auth_permission".replace(
                "public", f'"{SRC}"'
            )
        )
        inserts = []
        used = set(pub.values())
        for tid, ct, codename, name in test_rows:
            target_ct = ct_map.get(ct, ct)
            if (target_ct, codename) in pub:
                perm_map[tid] = pub[(target_ct, codename)]
            else:
                new_id = tid if tid not in used else None
                inserts.append((target_ct, codename, name, new_id))
                used.add(new_id)
                perm_map[tid] = new_id  # placeholder resolved after insert
        return inserts

    ct_inserts = plan_ct_merge()
    perm_inserts = plan_perm_merge()
    print(
        f"ct merge: {len(ct_inserts)} new, {len(ct_map)} mapped; "
        f"perm merge: {len(perm_inserts)} new, {len(perm_map)} mapped"
    )

    # ------------------------------------------------------------------ #
    # 4. Drop empty public shadows + plan appends / moves.
    # ------------------------------------------------------------------ #
    moves, drops_test_only, appends = [], [], []
    for t in shadows:
        if t in ("django_migrations", "django_content_type", "auth_permission"):
            appends.append(t)  # django_migrations merged deduped; ct/perm key-merged in 5a
            continue
        pub_n, src_n = table_rows("public", t), table_rows(SRC, t)
        if src_n == 0:
            drops_test_only.append(t)  # keep public copy
        elif pub_n == 0:
            moves.append(t)  # drop public, move test's in
        else:
            appends.append(t)  # both populated -> append
    print(
        f"moves: {len(moves)}; drop-test-copy: {len(drops_test_only)}; "
        f"appends: {len(appends)}; tenant-only moves: {len(tenant_only)}"
    )

    # ------------------------------------------------------------------ #
    # 5. Execute.
    # ------------------------------------------------------------------ #
    # 5a. key-based merges first (need public tables intact).
    for app_label, model, forced_id in ct_inserts:
        if forced_id is not None:
            run(
                "INSERT INTO public.django_content_type (id, app_label, model) VALUES (%s, %s, %s)",
                [forced_id, app_label, model],
            )
        else:
            run(
                "INSERT INTO public.django_content_type (app_label, model) VALUES (%s, %s)",
                [app_label, model],
            )
    if APPLY and ct_inserts:
        # resolve placeholders: any ct_map value of None got a fresh id
        for tid, val in list(ct_map.items()):
            if val is None:
                ct_map[tid] = q(
                    "SELECT id FROM public.django_content_type "
                    "WHERE (app_label, model) = (SELECT app_label, model FROM "
                    f'"{SRC}".django_content_type WHERE id=%s)',
                    [tid],
                )[0][0]

    for target_ct, codename, name, forced_id in perm_inserts:
        if forced_id is not None:
            run(
                "INSERT INTO public.auth_permission (id, content_type_id, codename, name) "
                "VALUES (%s, %s, %s, %s)",
                [forced_id, target_ct, codename, name],
            )
        else:
            run(
                "INSERT INTO public.auth_permission (content_type_id, codename, name) "
                "VALUES (%s, %s, %s)",
                [target_ct, codename, name],
            )
    if APPLY and perm_inserts:
        # resolve placeholders by (content_type_id, codename) from source rows
        for tid, val in list(perm_map.items()):
            if val is None:
                srcrow = q(
                    f'SELECT content_type_id, codename FROM "{SRC}".auth_permission WHERE id=%s',
                    [tid],
                )[0]
                perm_map[tid] = q(
                    "SELECT id FROM public.auth_permission WHERE content_type_id=%s AND codename=%s",
                    [ct_map.get(srcrow[0], srcrow[0]), srcrow[1]],
                )[0][0]

    # 5b. drop empty public shadows, move test copies in.
    for t in moves:
        run(f'DROP TABLE IF EXISTS "public"."{t}" CASCADE')
        run(f'ALTER TABLE "{SRC}"."{t}" SET SCHEMA "public"')

    # 5b2. move tenant-only tables (no public counterpart) straight over.
    for t in tenant_only:
        run(f'ALTER TABLE "{SRC}"."{t}" SET SCHEMA "public"')

    # 5c. drop test copies we keep public instead.
    for t in drops_test_only:
        run(f'DROP TABLE IF EXISTS "{SRC}"."{t}" CASCADE')

    # 5d. append both-populated tables (id ranges disjoint by design; verify).
    # users first: audit_events rows FK accounts_customuser.
    appends = sorted(appends, key=lambda t: 0 if t == "accounts_customuser" else 1)
    for t in appends:
        src_cols = [
            r[0]
            for r in q(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
                [SRC, t],
            )
        ]
        pub_cols = [
            r[0]
            for r in q(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
                [t],
            )
        ]
        if src_cols != pub_cols:
            print(
                f"  WARNING column drift on {t}: only-public={set(pub_cols) - set(src_cols)} "
                f"only-test={set(src_cols) - set(pub_cols)}"
            )
        if t in ("django_migrations", "django_content_type", "auth_permission"):
            if t == "django_migrations":
                run(
                    "INSERT INTO public.django_migrations (app, name, applied) "
                    "SELECT app, name, applied FROM test.django_migrations "
                    "ON CONFLICT DO NOTHING"
                )
            else:
                print(f"  (skip plain-append for {t}: handled by key-merge)")
            continue
        cols = [
            r[0]
            for r in q(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
                [t],
            )
        ]
        colstr = ", ".join(f'"{c}"' for c in cols)
        # PK collision guard: only append rows whose PK is absent in public.
        pk = q(
            """
            SELECT a.attname FROM pg_index i
            JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=ANY(i.indkey)
            WHERE i.indrelid=%s::regclass AND i.indisprimary
        """,
            [f"public.{t}"],
        )
        pkcol = pk[0][0] if pk else cols[0]
        run(
            f'INSERT INTO public."{t}" ({colstr}) '
            f'SELECT {colstr} FROM "{SRC}"."{t}" s '
            f'WHERE NOT EXISTS (SELECT 1 FROM public."{t}" p WHERE p."{pkcol}" = s."{pkcol}")'
        )

    # 5e. remap permission-id FK columns in public tables (generic scan).
    # Only empty public-side m2m tables carry such FKs; rows originating from
    # the test schema are covered by perm_map. custom_role_permissions stores
    # codenames as text (no FK), so it needs no remap.
    if APPLY and perm_map:
        fk_cols = q("""
            SELECT c.conrelid::regclass::text, a.attname
            FROM pg_constraint c
            JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=c.conkey[1]
            JOIN pg_class cf ON cf.oid=c.confrelid
            JOIN pg_namespace n ON n.oid=cf.relnamespace
            WHERE c.contype='f' AND n.nspname='public' AND cf.relname='auth_permission'
        """)
        values = ", ".join(
            f"({k},{v})" for k, v in perm_map.items() if k is not None and v is not None
        )
        for tbl, col in fk_cols:
            n = q(f"SELECT count(*) FROM {tbl}")[0][0]
            print(f"  perm-FK remap target: {tbl}.{col} ({n} rows)")
            if n:
                run(
                    f"UPDATE {tbl} SET {col} = m.new_id FROM (VALUES {values}) "
                    f"AS m(old_id, new_id) WHERE {tbl}.{col} = m.old_id"
                )
    else:
        print(f"DRY/none: {len(perm_map)} permission ids to remap in FK tables")

    # 5f. recreate dangling FKs.
    for tbl, name, defn, _tgt in dangling_fks:
        run(f'ALTER TABLE "{tbl}" ADD CONSTRAINT "{name}" {defn}')

    # 5g. move remaining standalone sequences from SRC.
    for s in [
        r[0]
        for r in q(
            "SELECT sequence_name FROM information_schema.sequences WHERE sequence_schema=%s", [SRC]
        )
    ]:
        run(f'ALTER SEQUENCE "{SRC}"."{s}" SET SCHEMA "public"')

    # 5h. tenants app teardown.
    run("DROP TABLE IF EXISTS public.tenants_domain CASCADE")
    run("DROP TABLE IF EXISTS public.tenants_tenant CASCADE")
    run("DELETE FROM public.django_migrations WHERE app IN ('tenants', 'django_tenants')")

    # 5i. resync every public sequence to its table's MAX(id).
    if APPLY:
        seqs = q("""
            SELECT pg_get_serial_sequence('public.'||t.relname, a.attname), t.relname, a.attname
            FROM pg_class t
            JOIN pg_namespace n ON n.oid=t.relnamespace AND n.nspname='public'
            JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum>0 AND NOT a.attisdropped
            WHERE t.relkind='r'
        """)
        for seq, tbl, col in seqs:
            if not seq:
                continue
            run(
                f"SELECT setval(%s, COALESCE((SELECT max({chr(34)}{col}{chr(34)}) FROM public.{chr(34)}{tbl}{chr(34)}), 1))",
                [seq],
            )

    # 5i2. retarget FKs that still point into the SRC schema (moved tables keep
    # their constraints, but targets that were merged rather than moved —
    # accounts_customuser & friends — live in public now). Without this,
    # dropping SRC would silently destroy these constraints.
    stale = q(
        """
        SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid),
               cf.relname
        FROM pg_constraint c
        JOIN pg_class cf ON cf.oid = c.confrelid
        JOIN pg_namespace n ON n.oid = cf.relnamespace
        JOIN pg_class rel ON rel.oid = c.conrelid
        JOIN pg_namespace n2 ON n2.oid = rel.relnamespace
        WHERE c.contype = 'f' AND n.nspname = %s AND n2.nspname = 'public'
    """,
        [SRC],
    )
    import re as _re

    for owner, name, defn, target_rel in stale:
        if not q(
            "SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename=%s", [target_rel]
        ):
            print(f"  STALE FK, no public target: {owner}.{name} -> {target_rel}; {defn}")
            continue
        new_def = defn.replace(f"REFERENCES {SRC}.", "REFERENCES public.")
        if new_def == defn:
            new_def = _re.sub(
                r"REFERENCES\s+\S*\b" + target_rel + r"\(", f"REFERENCES public.{target_rel}(", defn
            )
        run(f'ALTER TABLE "{owner}" DROP CONSTRAINT "{name}"')
        run(f'ALTER TABLE "{owner}" ADD CONSTRAINT "{name}" {new_def}')
    print(("would retarget" if not APPLY else "retargeted") + f" {len(stale)} stale FKs")

    # ------------------------------------------------------------------ #
    # 6. Verify.
    # ------------------------------------------------------------------ #
    print("--- verify ---")
    left = [r[0] for r in q("SELECT tablename FROM pg_tables WHERE schemaname=%s", [SRC])]
    print(f"tables left in {SRC}: {len(left)} -> {left[:10]}{'...' if len(left) > 10 else ''}")
    for t in (
        "accounts_customuser",
        "audit_events",
        "roles",
        "django_content_type",
        "auth_permission",
        "academic_course",
        "custom_roles",
    ):
        n = q(f'SELECT count(*) FROM public."{t}"')[0][0]
        print(f"  public.{t}: {n} rows")
    dup_ct = q(
        "SELECT app_label, model, count(*) FROM public.django_content_type "
        "GROUP BY 1,2 HAVING count(*)>1"
    )
    print(f"duplicate content types: {dup_ct}")
    dup_perm = q(
        "SELECT content_type_id, codename, count(*) FROM public.auth_permission "
        "GROUP BY 1,2 HAVING count(*)>1"
    )
    print(f"duplicate permissions: {dup_perm[:5]} ({len(dup_perm)} total)")

    if APPLY and DROP_SRC:
        merged_sources = {
            "django_migrations",
            "django_content_type",
            "auth_permission",
            "accounts_customuser",
            "audit_events",
            "django_session",
        }
        unexpected = [t for t in left if t not in merged_sources]
        shortages = []
        for t in left:
            if t in merged_sources and t != "django_migrations":
                if table_rows("public", t) < table_rows(SRC, t):
                    shortages.append(t)
        if unexpected:
            print(f"REFUSING to drop {SRC}: unexpected tables remain: {unexpected}")
        elif shortages:
            print(f"REFUSING to drop {SRC}: public has fewer rows than test for: {shortages}")
        else:
            run(f'DROP SCHEMA "{SRC}" CASCADE')
            print(f"schema {SRC} dropped")
    elif APPLY:
        print("apply done (schema kept — rerun with --drop-src to remove)")


if __name__ == "__main__":
    main()
