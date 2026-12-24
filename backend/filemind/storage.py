"""Read-only storage dashboard statistics."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

INSTALLER_ARCHIVE_EXTS = (".dmg", ".pkg", ".zip", ".7z", ".rar", ".tar", ".gz")
OLD_DOWNLOAD_DAYS = 90


def get_storage_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    now = time.time()
    old_cutoff = now - OLD_DOWNLOAD_DAYS * 86400.0

    # Total overview
    overview_row = conn.execute(
        "SELECT COUNT(*) AS file_count, COALESCE(SUM(size), 0) AS total_size FROM files"
    ).fetchone()

    # By source (source_app or root_kind)
    by_source = [
        dict(r)
        for r in conn.execute(
            """
            SELECT COALESCE(f.source_app, r.kind) AS source,
                   COUNT(*) AS file_count,
                   COALESCE(SUM(f.size), 0) AS total_size
              FROM files f
              JOIN roots r ON r.id = f.root_id
             GROUP BY COALESCE(f.source_app, r.kind)
             ORDER BY total_size DESC
            """
        ).fetchall()
    ]

    # By extension (top 20)
    by_ext = [
        dict(r)
        for r in conn.execute(
            """
            SELECT CASE WHEN ext = '' THEN '(无扩展名)' ELSE ext END AS ext,
                   COUNT(*) AS file_count,
                   COALESCE(SUM(size), 0) AS total_size
              FROM files
             GROUP BY ext
             ORDER BY total_size DESC
             LIMIT 20
            """
        ).fetchall()
    ]

    # Duplicate groups (same non-null hash, >= 2 files)
    dup_hashes = conn.execute(
        """
        SELECT hash, COUNT(*) AS cnt, MAX(size) AS file_size,
               (COUNT(*) - 1) * MAX(size) AS wasted_size
          FROM files
         WHERE hash IS NOT NULL AND hash != ''
         GROUP BY hash
        HAVING COUNT(*) >= 2
         ORDER BY wasted_size DESC
         LIMIT 100
        """
    ).fetchall()

    duplicates: list[dict[str, Any]] = []
    total_wasted = 0
    for dh in dup_hashes:
        items = [
            dict(r)
            for r in conn.execute(
                """
                SELECT f.id, f.name, f.path, f.size, f.mtime, f.source_app,
                       r.kind AS root_kind, r.label AS root_label, r.online
                  FROM files f
                  JOIN roots r ON r.id = f.root_id
                 WHERE f.hash = ?
                 ORDER BY r.kind = 'work' DESC, f.mtime DESC
                """,
                (dh["hash"],),
            ).fetchall()
        ]
        wasted = int(dh["wasted_size"] or 0)
        total_wasted += wasted
        duplicates.append(
            {
                "hash": dh["hash"],
                "count": dh["cnt"],
                "file_size": dh["file_size"],
                "wasted_size": wasted,
                "files": items,
            }
        )

    # Large files Top 50
    large_files = [
        dict(r)
        for r in conn.execute(
            """
            SELECT f.id, f.name, f.path, f.ext, f.size, f.mtime, f.source_app,
                   r.kind AS root_kind, r.label AS root_label, r.online
              FROM files f
              JOIN roots r ON r.id = f.root_id
             ORDER BY f.size DESC
             LIMIT 50
            """
        ).fetchall()
    ]

    # Old downloads (> 90 days in source roots)
    old_downloads = [
        dict(r)
        for r in conn.execute(
            """
            SELECT f.id, f.name, f.path, f.ext, f.size, f.mtime, f.source_app,
                   r.label AS root_label, r.online
              FROM files f
              JOIN roots r ON r.id = f.root_id
             WHERE r.kind = 'source' AND f.mtime < ?
             ORDER BY f.mtime ASC
             LIMIT 100
            """,
            (old_cutoff,),
        ).fetchall()
    ]

    # Installer / archive leftovers
    placeholders = ",".join("?" for _ in INSTALLER_ARCHIVE_EXTS)
    installer_archives = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT f.id, f.name, f.path, f.ext, f.size, f.mtime, f.source_app,
                   r.kind AS root_kind, r.label AS root_label, r.online
              FROM files f
              JOIN roots r ON r.id = f.root_id
             WHERE f.ext IN ({placeholders})
             ORDER BY f.size DESC
             LIMIT 100
            """,
            INSTALLER_ARCHIVE_EXTS,
        ).fetchall()
    ]

    return {
        "file_count": overview_row["file_count"],
        "total_size": overview_row["total_size"],
        "total_wasted_size": total_wasted,
        "duplicate_group_count": len(duplicates),
        "by_source": by_source,
        "by_ext": by_ext,
        "duplicates": duplicates,
        "large_files": large_files,
        "old_downloads": old_downloads,
        "installer_archives": installer_archives,
    }
