PRODUCTS_TABLE = "products"
VENDING_MACHINES_TABLE = "vending_machines"
WEEKLY_SALES_TABLE = "weekly_sales"
WEEKLY_SALES_ITEMS_TABLE = "weekly_sales_items"
INVENTORY_TABLE = "inventory"


CREATE_PRODUCTS_TABLE = f"""
CREATE TABLE IF NOT EXISTS {PRODUCTS_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    capacity TEXT NOT NULL,
    sale_price INTEGER NOT NULL CHECK (sale_price >= 0),
    cost INTEGER CHECK (cost IS NULL OR cost >= 0),
    display_order INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


CREATE_VENDING_MACHINES_TABLE = f"""
CREATE TABLE IF NOT EXISTS {VENDING_MACHINES_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT NOT NULL,
    location TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


CREATE_WEEKLY_SALES_TABLE = f"""
CREATE TABLE IF NOT EXISTS {WEEKLY_SALES_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vending_machine_id INTEGER NOT NULL,
    target_year INTEGER NOT NULL CHECK (target_year >= 1),
    target_week INTEGER NOT NULL CHECK (target_week BETWEEN 1 AND 53),
    week_start_date TEXT NOT NULL,
    week_end_date TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (vending_machine_id, target_year, target_week),
    FOREIGN KEY (vending_machine_id)
        REFERENCES {VENDING_MACHINES_TABLE} (id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT
);
"""


CREATE_WEEKLY_SALES_ITEMS_TABLE = f"""
CREATE TABLE IF NOT EXISTS {WEEKLY_SALES_ITEMS_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    weekly_sales_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    unit_price INTEGER NOT NULL CHECK (unit_price >= 0),
    sold_quantity INTEGER NOT NULL DEFAULT 0 CHECK (sold_quantity >= 0),
    replenishment_quantity INTEGER NOT NULL DEFAULT 0 CHECK (replenishment_quantity >= 0),
    remaining_quantity INTEGER NOT NULL DEFAULT 0 CHECK (remaining_quantity >= 0),
    sales_amount INTEGER NOT NULL DEFAULT 0 CHECK (sales_amount >= 0),
    sold_out_note TEXT,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (weekly_sales_id, product_id),
    FOREIGN KEY (weekly_sales_id)
        REFERENCES {WEEKLY_SALES_TABLE} (id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    FOREIGN KEY (product_id)
        REFERENCES {PRODUCTS_TABLE} (id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT
);
"""


CREATE_INVENTORY_TABLE = f"""
CREATE TABLE IF NOT EXISTS {INVENTORY_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vending_machine_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    current_quantity INTEGER NOT NULL DEFAULT 0 CHECK (current_quantity >= 0),
    last_updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (vending_machine_id, product_id),
    FOREIGN KEY (vending_machine_id)
        REFERENCES {VENDING_MACHINES_TABLE} (id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    FOREIGN KEY (product_id)
        REFERENCES {PRODUCTS_TABLE} (id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT
);
"""


CREATE_TABLE_STATEMENTS = (
    CREATE_PRODUCTS_TABLE,
    CREATE_VENDING_MACHINES_TABLE,
    CREATE_WEEKLY_SALES_TABLE,
    CREATE_WEEKLY_SALES_ITEMS_TABLE,
    CREATE_INVENTORY_TABLE,
)


CREATE_INTERNAL_SLOTS = """
CREATE TABLE IF NOT EXISTS internal_slots (
    vending_machine_id INTEGER NOT NULL,
    cl_number INTEGER NOT NULL CHECK (cl_number BETWEEN 1 AND 25),
    product_id INTEGER,
    PRIMARY KEY (vending_machine_id, cl_number),
    FOREIGN KEY (vending_machine_id) REFERENCES vending_machines(id) ON DELETE RESTRICT,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT
);
"""

CREATE_DISPLAY_SLOTS = """
CREATE TABLE IF NOT EXISTS display_slots (
    vending_machine_id INTEGER NOT NULL,
    row_number INTEGER NOT NULL CHECK (row_number BETWEEN 1 AND 3),
    column_number INTEGER NOT NULL CHECK (column_number BETWEEN 1 AND 10),
    cl_number INTEGER,
    PRIMARY KEY (vending_machine_id, row_number, column_number),
    FOREIGN KEY (vending_machine_id) REFERENCES vending_machines(id) ON DELETE RESTRICT,
    FOREIGN KEY (vending_machine_id, cl_number)
        REFERENCES internal_slots(vending_machine_id, cl_number) ON DELETE RESTRICT
);
"""

CREATE_SALES_CONFIRMATIONS = """
CREATE TABLE IF NOT EXISTS sales_confirmations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vending_machine_id INTEGER NOT NULL,
    previous_checked_at TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    note TEXT,
    layout_snapshot TEXT NOT NULL CHECK (json_valid(layout_snapshot)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (previous_checked_at < checked_at),
    UNIQUE (vending_machine_id, checked_at),
    FOREIGN KEY (vending_machine_id) REFERENCES vending_machines(id) ON DELETE RESTRICT
);
"""

CREATE_SALES_CONFIRMATION_ITEMS = """
CREATE TABLE IF NOT EXISTS sales_confirmation_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sales_confirmation_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    capacity TEXT NOT NULL,
    temperature TEXT CHECK (temperature IN ('HOT', 'ICE')),
    image_path TEXT,
    unit_price INTEGER NOT NULL CHECK (unit_price >= 0),
    sold_quantity INTEGER NOT NULL CHECK (sold_quantity >= 0),
    sales_amount INTEGER NOT NULL CHECK (sales_amount = unit_price * sold_quantity),
    cl_numbers TEXT NOT NULL CHECK (json_valid(cl_numbers)),
    display_positions TEXT NOT NULL CHECK (json_valid(display_positions)),
    UNIQUE (sales_confirmation_id, product_id),
    FOREIGN KEY (sales_confirmation_id) REFERENCES sales_confirmations(id) ON DELETE RESTRICT,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT
);
"""

# A newly inserted machine always receives the same fixed, initially empty grid.
CREATE_MACHINE_SLOTS_TRIGGER = """
CREATE TRIGGER IF NOT EXISTS initialize_machine_slots
AFTER INSERT ON vending_machines
BEGIN
    INSERT INTO internal_slots (vending_machine_id, cl_number) VALUES
""" + ",\n".join(f"(NEW.id, {cl})" for cl in range(1, 26)) + ";\n" + """
    INSERT INTO display_slots (vending_machine_id, row_number, column_number) VALUES
""" + ",\n".join(
    f"(NEW.id, {row}, {column})" for row in range(1, 4) for column in range(1, 11)
) + ";\nEND;"

EXTENSION_TABLE_STATEMENTS = (
    CREATE_INTERNAL_SLOTS,
    CREATE_DISPLAY_SLOTS,
    CREATE_SALES_CONFIRMATIONS,
    CREATE_SALES_CONFIRMATION_ITEMS,
    CREATE_MACHINE_SLOTS_TRIGGER,
)
