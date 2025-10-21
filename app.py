import sqlite3
from pathlib import Path
from typing import Dict, List, Optional
import streamlit as st
from datetime import date, timedelta
import pandas as pd

DB_PATH = Path("expenses.db")

# ---------------- Schema ----------------
EXPENSES_SCHEMA = """
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    category TEXT NOT NULL,
    subcategory TEXT,
    description TEXT,
    amount REAL NOT NULL CHECK (amount > 0),
    method TEXT NOT NULL,
    meta TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
"""

INCOMES_SCHEMA = """
CREATE TABLE IF NOT EXISTS incomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    source TEXT NOT NULL,          -- salário, freelas, reembolso, etc.
    description TEXT,
    amount REAL NOT NULL CHECK (amount > 0),
    method TEXT NOT NULL,          -- PIX, TED, etc.
    created_at TEXT DEFAULT (datetime('now'))
);
"""

NEEDED_COLS = {"subcategory", "meta"}  # retrocompatível p/ expenses


# ---------------- Conn & Schema ----------------
def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def ensure_schema(conn: sqlite3.Connection):
    with conn:
        conn.executescript(EXPENSES_SCHEMA)
        conn.executescript(INCOMES_SCHEMA)
    # migração leve para quem tinha versão sem colunas novas
    cur = conn.execute("PRAGMA table_info(expenses);")
    existing = {row[1] for row in cur.fetchall()}
    missing = NEEDED_COLS - existing
    for col in missing:
        with conn:
            conn.execute(f"ALTER TABLE expenses ADD COLUMN {col} TEXT;")


# ---------------- Inserts ----------------
def insert_expense(conn, data: Dict):
    sql = """
    INSERT INTO expenses (date, category, subcategory, description, amount, method, meta)
    VALUES (:date, :category, :subcategory, :description, :amount, :method, :meta);
    """
    with conn:
        conn.execute(sql, data)


def insert_income(conn, data: Dict):
    sql = """
    INSERT INTO incomes (date, source, description, amount, method)
    VALUES (:date, :source, :description, :amount, :method);
    """
    with conn:
        conn.execute(sql, data)


# ---------------- Updates / Deletes ----------------
def update_expense(conn, data: Dict):
    sql = """
    UPDATE expenses
       SET date=:date, category=:category, subcategory=:subcategory,
           description=:description, amount=:amount, method=:method, meta=:meta
     WHERE id=:id;
    """
    with conn:
        conn.execute(sql, data)


def update_income(conn, data: Dict):
    sql = """
    UPDATE incomes
       SET date=:date, source=:source, description=:description,
           amount=:amount, method=:method
     WHERE id=:id;
    """
    with conn:
        conn.execute(sql, data)


def delete_row(conn, table: str, row_id: int):
    with conn:
        conn.execute(f"DELETE FROM {table} WHERE id=?;", (row_id,))


def get_row(conn, table: str, row_id: int) -> Dict:
    cols = {
        "expenses": "id,date,category,subcategory,description,amount,method,meta",
        "incomes": "id,date,source,description,amount,method",
    }[table]
    row = conn.execute(f"SELECT {cols} FROM {table} WHERE id=?;", (row_id,)).fetchone()
    if not row:
        return {}
    keys = cols.split(",")
    return dict(zip(keys, row))


# ---------------- Queries ----------------
def distinct_values(conn, col: str, table: str) -> List[str]:
    q = f"SELECT DISTINCT {col} FROM {table} WHERE {col} IS NOT NULL ORDER BY {col};"
    rows = conn.execute(q).fetchall()
    return [r[0] for r in rows if r[0] is not None]


def fetch_expenses(
    conn,
    start_date: str,
    end_date: str,
    categories: Optional[List[str]] = None,
    methods: Optional[List[str]] = None,
) -> pd.DataFrame:
    where = ["date BETWEEN ? AND ?"]
    params: List = [start_date, end_date]
    if categories:
        where.append("category IN ({})".format(",".join(["?"] * len(categories))))
        params += categories
    if methods:
        where.append("method IN ({})".format(",".join(["?"] * len(methods))))
        params += methods
    sql = f"""
    SELECT id, date, category, subcategory, description, amount, method, meta
    FROM expenses
    WHERE {' AND '.join(where)}
    ORDER BY date DESC, id DESC;
    """
    df = pd.read_sql_query(sql, conn, params=params)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"]).dt.date.astype(str)
        df["amount"] = df["amount"].astype(float)
    return df


def fetch_incomes(
    conn, start_date: str, end_date: str, methods: Optional[List[str]] = None
) -> pd.DataFrame:
    where = ["date BETWEEN ? AND ?"]
    params: List = [start_date, end_date]
    if methods:
        where.append("method IN ({})".format(",".join(["?"] * len(methods))))
        params += methods
    sql = f"""
    SELECT id, date, source, description, amount, method
    FROM incomes
    WHERE {' AND '.join(where)}
    ORDER BY date DESC, id DESC;
    """
    df = pd.read_sql_query(sql, conn, params=params)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"]).dt.date.astype(str)
        df["amount"] = df["amount"].astype(float)
    return df


# ---------------- UI & State ----------------
st.set_page_config(page_title="Controlador de Gastos", page_icon="💸", layout="wide")
st.sidebar.title("💸 Controlador de Gastos")
page = st.sidebar.radio("Navegação", ["Registrar", "Visão Geral"])

conn = get_conn()
ensure_schema(conn)
st.sidebar.success(f"Banco pronto: {DB_PATH.resolve().name}")

# estado (para “modal” de edição/remoção)
for key, default in {
    "editing_expense_id": None,
    "deleting_expense_id": None,
    "editing_income_id": None,
    "deleting_income_id": None,
}.items():
    if key not in st.session_state:
        st.session_state[key] = default

st.title("Controlador de Gastos")

CATEGORIES = [
    "Despesas fixas",
    "Transporte",
    "Assinaturas",
    "Alimentação",
    "iFood",
    "Investimentos",
    "Esporte",
    "Lazer",
    "Imprevistos",
]
INV_TYPES = ["CDB", "Ações", "FIIs", "Cripto"]
CRYPTO_CHOICES = ["SOL", "XRP", "BTC", "XLM", "ADA", "BABYDOGE", "DOGE"]
METHODS = ["PIX", "Débito", "Crédito", "Dinheiro", "TED/DOC", "Boleto", "Outro"]


def category_help(cat: str) -> str:
    hints = {
        "Despesas fixas": "Aluguel, condomínio, luz, internet, etc.",
        "Transporte": "Ônibus, Uber, combustível, estacionamento.",
        "Assinaturas": "Netflix, Spotify, iCloud, etc.",
        "Alimentação": "Supermercado, padaria, restaurantes (fora iFood).",
        "iFood": "Pedidos pelo app iFood.",
        "Investimentos": "CDB, Ações, FIIs ou Cripto.",
        "Esporte": "Academia, mensalidades, materiais esportivos.",
        "Lazer": "Cinema, viagens, passeios.",
        "Imprevistos": "Multas, consertos, despesas inesperadas.",
    }
    return hints.get(cat, "")


# ---------------- PÁGINAS ----------------
if page == "Registrar":
    st.caption("Registre despesas e receitas.")
    tab_exp, tab_inc = st.tabs(["➖ Despesa", "➕ Receita"])

    # ----- Despesa -----
    with tab_exp:
        st.subheader("Registrar despesa")
        with st.form("expense_form", clear_on_submit=True):
            c1, c2, c3 = st.columns([1, 1, 1])
            with c1:
                d = st.date_input("Data", value=date.today(), format="YYYY-MM-DD")
            with c2:
                category = st.selectbox("Categoria", CATEGORIES)
            with c3:
                method = st.selectbox("Método de pagamento", METHODS)

            st.caption(category_help(category))
            subcategory: Optional[str] = None
            meta: Optional[str] = None
            if category == "Investimentos":
                inv_type = st.selectbox("Tipo de investimento", INV_TYPES)
                subcategory = inv_type
                if inv_type == "Cripto":
                    crypto = st.selectbox("Cripto", CRYPTO_CHOICES, index=2)
                    meta = crypto
            else:
                subcategory = st.text_input(
                    "Subcategoria (opcional)",
                    placeholder="ex.: Uber, Mercado, Conta de luz",
                )

            description = st.text_area(
                "Descrição (opcional)", placeholder="Curto e objetivo"
            )
            amount = st.number_input("Valor", min_value=0.01, step=0.01, format="%.2f")
            submitted = st.form_submit_button("Salvar despesa")

        if submitted:
            payload = {
                "date": d.strftime("%Y-%m-%d"),
                "category": category,
                "subcategory": (subcategory or None),
                "description": (description or None),
                "amount": float(amount),
                "method": method,
                "meta": (meta or None),
            }
            try:
                insert_expense(conn, payload)
                st.success("✅ Despesa salva.")
                with st.expander("Dados da despesa"):
                    st.json(payload)
            except Exception as e:
                st.error(f"Erro ao salvar: {e}")

    # ----- Receita -----
    with tab_inc:
        st.subheader("Registrar receita")
        with st.form("income_form", clear_on_submit=True):
            c1, c2 = st.columns([1, 1])
            with c1:
                d_i = st.date_input(
                    "Data", value=date.today(), format="YYYY-MM-DD", key="income_date"
                )
            with c2:
                method_i = st.selectbox(
                    "Método de recebimento", METHODS, key="income_method"
                )
            source = st.text_input("Origem", placeholder="Salário, Freela, Reembolso…")
            desc_i = st.text_area("Descrição (opcional)", key="income_desc")
            amount_i = st.number_input(
                "Valor", min_value=0.01, step=0.01, format="%.2f", key="income_amount"
            )
            submitted_i = st.form_submit_button("Salvar receita")

        if submitted_i:
            payload_i = {
                "date": d_i.strftime("%Y-%m-%d"),
                "source": source or "Origem não informada",
                "description": (desc_i or None),
                "amount": float(amount_i),
                "method": method_i,
            }
            try:
                insert_income(conn, payload_i)
                st.success("✅ Receita salva.")
                with st.expander("Dados da receita"):
                    st.json(payload_i)
            except Exception as e:
                st.error(f"Erro ao salvar: {e}")

elif page == "Visão Geral":
    st.caption("Tabela + filtros + totais (despesa, receita, saldo).")
    st.subheader("Visão Geral")

    # período padrão = mês atual
    today = date.today()
    month_start = today.replace(day=1)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    month_end = next_month - timedelta(days=1)

    c1, c2, c3 = st.columns([1.2, 1, 1])
    with c1:
        start = st.date_input("Início", value=month_start, format="YYYY-MM-DD")
        end = st.date_input("Fim", value=month_end, format="YYYY-MM-DD")
        if start > end:
            st.warning("Período inválido: 'Início' deve ser ≤ 'Fim'.")
    # opções do banco
    avail_categories = distinct_values(conn, "category", "expenses") or CATEGORIES
    avail_methods_exp = distinct_values(conn, "method", "expenses")
    avail_methods_inc = distinct_values(conn, "method", "incomes")
    avail_methods = sorted(
        set((avail_methods_exp or []) + (avail_methods_inc or []) + METHODS)
    )

    with c2:
        sel_cats = st.multiselect(
            "Categorias (despesas)", avail_categories, default=avail_categories
        )
    with c3:
        sel_methods = st.multiselect(
            "Métodos (ambos)", avail_methods, default=avail_methods
        )

    # carrega dados filtrados
    df_exp = fetch_expenses(
        conn,
        start_date=start.strftime("%Y-%m-%d"),
        end_date=end.strftime("%Y-%m-%d"),
        categories=sel_cats,
        methods=sel_methods,
    )
    df_inc = fetch_incomes(
        conn,
        start_date=start.strftime("%Y-%m-%d"),
        end_date=end.strftime("%Y-%m-%d"),
        methods=sel_methods,
    )

    # métricas principais
    total_desp = float(df_exp["amount"].sum()) if not df_exp.empty else 0.0
    total_rec = float(df_inc["amount"].sum()) if not df_inc.empty else 0.0
    saldo = total_rec - total_desp

    m1, m2, m3 = st.columns(3)
    fmt = lambda v: f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    with m1:
        st.metric("Despesas (R$)", fmt(total_desp))
    with m2:
        st.metric("Receitas (R$)", fmt(total_rec))
    with m3:
        st.metric("Saldo (R$)", fmt(saldo), delta=None)

    # tabela de despesas
    st.markdown("### Despesas do período")
    if df_exp.empty:
        st.info("Nenhuma despesa no período/filtros selecionados.")
    else:
        st.dataframe(df_exp, use_container_width=True, hide_index=True)

    # tabela de receitas
    with st.expander("Ver receitas do período"):
        if df_inc.empty:
            st.info("Nenhuma receita no período/filtros selecionados.")
        else:
            st.dataframe(
                df_inc.rename(columns={"source": "source (origem)"}),
                use_container_width=True,
                hide_index=True,
            )

    # resumo por categoria (despesas)
    if not df_exp.empty:
        st.markdown("### Despesas por categoria (R$)")
        por_cat = (
            df_exp.groupby("category", as_index=False)["amount"]
            .sum()
            .sort_values("amount", ascending=False)
        )
        st.dataframe(
            por_cat.rename(columns={"category": "Categoria", "amount": "Total"}),
            use_container_width=True,
            hide_index=True,
        )

    # linha diária (despesas)
    daily = df_exp.groupby("date", as_index=False)["amount"].sum().sort_values("date")
    if daily.empty:
        st.info("Sem dados diários de despesas para o período selecionado.")
    else:
        st.markdown("### Evolução diária de despesas")
        st.line_chart(daily.set_index("date")["amount"], use_container_width=True)

    # ================= CRUD por linha =================

    # ----- Ações por linha: DESPESAS -----
    st.markdown("#### Ações (Despesas)")
    if df_exp.empty:
        st.caption("—")
    else:
        for _, r in df_exp.iterrows():
            col_a, col_b, col_c, col_d, col_e, col_f = st.columns(
                [1.1, 1.2, 1.2, 0.9, 0.9, 1.1]
            )
            with col_a:
                st.write(f"**{r['date']}**")
            with col_b:
                st.write(
                    f"{r['category']}"
                    + (f" · {r['subcategory']}" if pd.notna(r["subcategory"]) else "")
                )
            with col_c:
                st.write(
                    f"R$ {r['amount']:,.2f}".replace(",", "X")
                    .replace(".", ",")
                    .replace("X", ".")
                )
            with col_d:
                if st.button(
                    "Editar", key=f"exp_edit_{r['id']}", use_container_width=True
                ):
                    st.session_state.editing_expense_id = int(r["id"])
            with col_e:
                if st.button(
                    "Excluir", key=f"exp_del_{r['id']}", use_container_width=True
                ):
                    st.session_state.deleting_expense_id = int(r["id"])
            with col_f:
                st.caption(r["method"])

        # Painel de EDIÇÃO de despesa
        if st.session_state.editing_expense_id is not None:
            st.markdown("---")
            st.markdown("### ✏️ Editar despesa")
            current = get_row(conn, "expenses", st.session_state.editing_expense_id)
            if not current:
                st.error("Registro não encontrado.")
                st.session_state.editing_expense_id = None
            else:
                with st.form("edit_expense_form"):
                    cc1, cc2, cc3 = st.columns([1, 1, 1])
                    with cc1:
                        d_ed = st.date_input(
                            "Data",
                            value=pd.to_datetime(current["date"]).date(),
                            format="YYYY-MM-DD",
                        )
                    with cc2:
                        cat_ed = st.selectbox(
                            "Categoria",
                            CATEGORIES,
                            index=(
                                CATEGORIES.index(current["category"])
                                if current["category"] in CATEGORIES
                                else 0
                            ),
                        )
                    with cc3:
                        met_ed = st.selectbox(
                            "Método",
                            METHODS,
                            index=(
                                METHODS.index(current["method"])
                                if current["method"] in METHODS
                                else 0
                            ),
                        )

                    if cat_ed == "Investimentos":
                        sub_ed = st.selectbox(
                            "Tipo de investimento",
                            INV_TYPES,
                            index=(
                                INV_TYPES.index(current["subcategory"])
                                if current["subcategory"] in INV_TYPES
                                else 0
                            ),
                        )
                        meta_ed = st.selectbox(
                            "Cripto (se aplicável)",
                            CRYPTO_CHOICES,
                            index=(
                                CRYPTO_CHOICES.index(current["meta"])
                                if (
                                    current["subcategory"] == "Cripto"
                                    and current["meta"] in CRYPTO_CHOICES
                                )
                                else 2
                            ),
                        )
                    else:
                        sub_ed = st.text_input(
                            "Subcategoria (opcional)",
                            value=current["subcategory"] or "",
                        )
                        meta_ed = st.text_input(
                            "Meta/observação (opcional)", value=current["meta"] or ""
                        )

                    desc_ed = st.text_area(
                        "Descrição (opcional)", value=current["description"] or ""
                    )
                    amt_ed = st.number_input(
                        "Valor",
                        min_value=0.01,
                        step=0.01,
                        format="%.2f",
                        value=float(current["amount"]),
                    )

                    c_ok, c_cancel = st.columns(2)
                    with c_ok:
                        ok = st.form_submit_button("Salvar alterações")
                    with c_cancel:
                        cancel = st.form_submit_button("Cancelar")

                if ok:
                    payload_upd = {
                        "id": current["id"],
                        "date": d_ed.strftime("%Y-%m-%d"),
                        "category": cat_ed,
                        "subcategory": sub_ed if sub_ed else None,
                        "description": desc_ed if desc_ed else None,
                        "amount": float(amt_ed),
                        "method": met_ed,
                        "meta": meta_ed if meta_ed else None,
                    }
                    try:
                        if payload_upd["amount"] <= 0:
                            st.error("Valor deve ser maior que 0.")
                        else:
                            update_expense(conn, payload_upd)
                            st.success("✅ Despesa atualizada.")
                            st.session_state.editing_expense_id = None
                            st.experimental_rerun()
                    except Exception as e:
                        st.error(f"Erro ao atualizar: {e}")

                if cancel:
                    st.session_state.editing_expense_id = None
                    st.experimental_rerun()

        # Painel de EXCLUSÃO de despesa
        if st.session_state.deleting_expense_id is not None:
            st.markdown("---")
            st.markdown("### 🗑️ Excluir despesa")
            rid = st.session_state.deleting_expense_id
            cur = get_row(conn, "expenses", rid)
            if not cur:
                st.error("Registro não encontrado.")
                st.session_state.deleting_expense_id = None
            else:
                st.warning(
                    f"Tem certeza que deseja excluir a despesa #{rid} em {cur['date']} "
                    f"(R$ {float(cur['amount']):,.2f})?".replace(",", "X")
                    .replace(".", ",")
                    .replace("X", ".")
                )
                col_yes, col_no = st.columns(2)
                with col_yes:
                    if st.button(
                        "Confirmar exclusão",
                        key=f"exp_del_yes_{rid}",
                        use_container_width=True,
                    ):
                        try:
                            delete_row(conn, "expenses", rid)
                            st.success("✅ Despesa excluída.")
                            st.session_state.deleting_expense_id = None
                            st.experimental_rerun()
                        except Exception as e:
                            st.error(f"Erro ao excluir: {e}")
                with col_no:
                    if st.button(
                        "Cancelar", key=f"exp_del_no_{rid}", use_container_width=True
                    ):
                        st.session_state.deleting_expense_id = None
                        st.experimental_rerun()

    # ----- Ações por linha: RECEITAS -----
    st.markdown("#### Ações (Receitas)")
    if df_inc.empty:
        st.caption("—")
    else:
        for _, r in df_inc.iterrows():
            col_a, col_b, col_c, col_d, col_e, col_f = st.columns(
                [1.1, 1.2, 1.2, 0.9, 0.9, 1.1]
            )
            with col_a:
                st.write(f"**{r['date']}**")
            with col_b:
                st.write(f"{r['source']}")
            with col_c:
                st.write(
                    f"R$ {r['amount']:,.2f}".replace(",", "X")
                    .replace(".", ",")
                    .replace("X", ".")
                )
            with col_d:
                if st.button(
                    "Editar", key=f"inc_edit_{r['id']}", use_container_width=True
                ):
                    st.session_state.editing_income_id = int(r["id"])
            with col_e:
                if st.button(
                    "Excluir", key=f"inc_del_{r['id']}", use_container_width=True
                ):
                    st.session_state.deleting_income_id = int(r["id"])
            with col_f:
                st.caption(r["method"])

        # Edição de receita
        if st.session_state.editing_income_id is not None:
            st.markdown("---")
            st.markdown("### ✏️ Editar receita")
            current = get_row(conn, "incomes", st.session_state.editing_income_id)
            if not current:
                st.error("Registro não encontrado.")
                st.session_state.editing_income_id = None
            else:
                with st.form("edit_income_form"):
                    cc1, cc2, cc3 = st.columns([1, 1, 1])
                    with cc1:
                        d_ed = st.date_input(
                            "Data",
                            value=pd.to_datetime(current["date"]).date(),
                            format="YYYY-MM-DD",
                        )
                    with cc2:
                        src_ed = st.text_input("Origem", value=current["source"])
                    with cc3:
                        met_ed = st.selectbox(
                            "Método",
                            METHODS,
                            index=(
                                METHODS.index(current["method"])
                                if current["method"] in METHODS
                                else 0
                            ),
                        )

                    desc_ed = st.text_area(
                        "Descrição (opcional)", value=current["description"] or ""
                    )
                    amt_ed = st.number_input(
                        "Valor",
                        min_value=0.01,
                        step=0.01,
                        format="%.2f",
                        value=float(current["amount"]),
                    )

                    c_ok, c_cancel = st.columns(2)
                    with c_ok:
                        ok = st.form_submit_button("Salvar alterações")
                    with c_cancel:
                        cancel = st.form_submit_button("Cancelar")

                if ok:
                    payload_upd = {
                        "id": current["id"],
                        "date": d_ed.strftime("%Y-%m-%d"),
                        "source": src_ed or "Origem não informada",
                        "description": desc_ed or None,
                        "amount": float(amt_ed),
                        "method": met_ed,
                    }
                    try:
                        if payload_upd["amount"] <= 0:
                            st.error("Valor deve ser maior que 0.")
                        else:
                            update_income(conn, payload_upd)
                            st.success("✅ Receita atualizada.")
                            st.session_state.editing_income_id = None
                            st.experimental_rerun()
                    except Exception as e:
                        st.error(f"Erro ao atualizar: {e}")

                if cancel:
                    st.session_state.editing_income_id = None
                    st.experimental_rerun()

        # Exclusão de receita
        if st.session_state.deleting_income_id is not None:
            st.markdown("---")
            st.markdown("### 🗑️ Excluir receita")
            rid = st.session_state.deleting_income_id
            cur = get_row(conn, "incomes", rid)
            if not cur:
                st.error("Registro não encontrado.")
                st.session_state.deleting_income_id = None
            else:
                st.warning(
                    f"Tem certeza que deseja excluir a receita #{rid} em {cur['date']} "
                    f"(R$ {float(cur['amount']):,.2f})?".replace(",", "X")
                    .replace(".", ",")
                    .replace("X", ".")
                )
                col_yes, col_no = st.columns(2)
                with col_yes:
                    if st.button(
                        "Confirmar exclusão",
                        key=f"inc_del_yes_{rid}",
                        use_container_width=True,
                    ):
                        try:
                            delete_row(conn, "incomes", rid)
                            st.success("✅ Receita excluída.")
                            st.session_state.deleting_income_id = None
                            st.experimental_rerun()
                        except Exception as e:
                            st.error(f"Erro ao excluir: {e}")
                with col_no:
                    if st.button(
                        "Cancelar", key=f"inc_del_no_{rid}", use_container_width=True
                    ):
                        st.session_state.deleting_income_id = None
                        st.experimental_rerun()
