"""Create ``examples/bookstore.db``, a small demo database for SQLite Workbench.

It contains related tables with foreign keys, an index, a view, a trigger,
a JSON column and a BLOB column with tiny PNG images, so every feature of the
application can be shown with it.

Usage::

    python examples/create_sample_db.py [output_path]
"""

from __future__ import annotations

import json
import random
import sqlite3
import struct
import sys
import zlib
from pathlib import Path

SCHEMA = """
CREATE TABLE authors (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL,
    country TEXT,
    born    INTEGER
);

CREATE TABLE books (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    title     TEXT NOT NULL,
    author_id INTEGER NOT NULL REFERENCES authors(id),
    year      INTEGER CHECK (year > 0),
    price     REAL DEFAULT 0.0,
    genre     TEXT COLLATE NOCASE,
    cover     BLOB
);

CREATE TABLE customers (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL,
    email   TEXT UNIQUE,
    city    TEXT,
    profile TEXT
);

CREATE TABLE orders (
    id          INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    order_date  TEXT NOT NULL,
    total       REAL NOT NULL DEFAULT 0
);

CREATE TABLE order_items (
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    book_id  INTEGER NOT NULL REFERENCES books(id),
    quantity INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (order_id, book_id)
) WITHOUT ROWID;

CREATE TABLE sales_by_month (
    month   TEXT PRIMARY KEY,
    revenue REAL
);

CREATE INDEX idx_books_author ON books(author_id);
CREATE INDEX idx_orders_customer_date ON orders(customer_id, order_date);

CREATE VIEW book_details AS
SELECT b.id, b.title, a.name AS author, b.year, b.price, b.genre
FROM books AS b JOIN authors AS a ON a.id = b.author_id;

CREATE TRIGGER trg_order_items_total AFTER INSERT ON order_items
BEGIN
    UPDATE orders
    SET total = total + NEW.quantity * (SELECT price FROM books WHERE id = NEW.book_id)
    WHERE id = NEW.order_id;
END;
"""

AUTHORS = [
    ("Orhan Pamuk", "Turkey", 1952),
    ("Sabahattin Ali", "Turkey", 1907),
    ("Jane Austen", "United Kingdom", 1775),
    ("George Orwell", "United Kingdom", 1903),
    ("Fyodor Dostoevsky", "Russia", 1821),
    ("Gabriel García Márquez", "Colombia", 1927),
    ("Haruki Murakami", "Japan", 1949),
    ("Chimamanda Ngozi Adichie", "Nigeria", 1977),
]

BOOKS = [
    ("My Name Is Red", 1, 1998, 14.5, "Historical"),
    ("Snow", 1, 2002, 13.0, "Political"),
    ("Madonna in a Fur Coat", 2, 1943, 9.9, "Romance"),
    ("Pride and Prejudice", 3, 1813, 7.5, "Romance"),
    ("Emma", 3, 1815, 7.0, "Romance"),
    ("Nineteen Eighty-Four", 4, 1949, 10.0, "Dystopian"),
    ("Animal Farm", 4, 1945, 6.5, "Satire"),
    ("Crime and Punishment", 5, 1866, 11.0, "Philosophical"),
    ("The Idiot", 5, 1869, 11.5, "Philosophical"),
    ("One Hundred Years of Solitude", 6, 1967, 15.0, "Magical realism"),
    ("Kafka on the Shore", 7, 2002, 13.5, "Magical realism"),
    ("Norwegian Wood", 7, 1987, 12.0, "Romance"),
    ("Half of a Yellow Sun", 8, 2006, 12.5, "Historical"),
    ("Americanah", 8, 2013, 13.0, "Contemporary"),
]

CITIES = ["Istanbul", "Ankara", "Izmir", "London", "Berlin", "Tokyo", "Lagos", "Bogotá"]
FIRST = ["Ayşe", "Mehmet", "Elif", "Can", "Anna", "John", "Yuki", "Ngozi", "Carlos", "Zeynep"]
LAST = ["Yılmaz", "Kaya", "Demir", "Smith", "Müller", "Tanaka", "Okafor", "García"]


def make_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """Return the bytes of a small single-colour PNG image (pure Python, no Pillow)."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def create_sample_db(path: Path, customers: int = 200, orders: int = 1500) -> Path:
    """Create the bookstore demo database at ``path`` (overwriting it) and return the path."""
    if path.exists():
        path.unlink()
    rng = random.Random(42)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.executemany("INSERT INTO authors (name, country, born) VALUES (?, ?, ?)", AUTHORS)
        for title, author_id, year, price, genre in BOOKS:
            cover = make_png(24, 32, (rng.randrange(256), rng.randrange(256), rng.randrange(256)))
            conn.execute(
                "INSERT INTO books (title, author_id, year, price, genre, cover) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (title, author_id, year, price, genre, cover),
            )
        for i in range(1, customers + 1):
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            email = f"customer{i}@example.com"
            profile = json.dumps(
                {"newsletter": rng.random() < 0.5, "tags": rng.sample(["vip", "student", "new", "gift"], 2)}
            )
            city = rng.choice(CITIES) if rng.random() > 0.1 else None
            conn.execute(
                "INSERT INTO customers (id, name, email, city, profile) VALUES (?, ?, ?, ?, ?)",
                (i, name, email, city, profile),
            )
        for order_id in range(1, orders + 1):
            month = rng.randint(1, 12)
            day = rng.randint(1, 28)
            conn.execute(
                "INSERT INTO orders (id, customer_id, order_date) VALUES (?, ?, ?)",
                (order_id, rng.randint(1, customers), f"2025-{month:02d}-{day:02d}"),
            )
            for book_id in rng.sample(range(1, len(BOOKS) + 1), rng.randint(1, 3)):
                conn.execute(
                    "INSERT INTO order_items (order_id, book_id, quantity) VALUES (?, ?, ?)",
                    (order_id, book_id, rng.randint(1, 4)),
                )
        conn.execute(
            "INSERT INTO sales_by_month (month, revenue) "
            "SELECT substr(order_date, 1, 7), round(sum(total), 2) FROM orders GROUP BY 1"
        )
        conn.commit()
    finally:
        conn.close()
    return path


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("bookstore.db")
    print(f"Created {create_sample_db(target)}")
