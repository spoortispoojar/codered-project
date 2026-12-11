"""Idempotent CLI seeder for the sample Enterprise Banking Knowledge Graph.

Uses primary Neo4j credentials from app.config.Settings and WRITE_ACCESS transactions,
completely isolated from the read-only FastAPI graph exploration endpoints.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import sys
import time
from typing import Any, Callable, Optional

from neo4j import Driver, GraphDatabase, READ_ACCESS, WRITE_ACCESS
from neo4j.exceptions import Neo4jError

from app.config import Settings
from app.services.neo4j_service import _escape_cypher_identifier

NODE_LABELS: tuple[str, ...] = (
    "Application",
    "Program",
    "Function",
    "Variable",
    "DatabaseTable",
    "Field",
    "BusinessRule",
)

RELATIONSHIP_TYPES: tuple[str, ...] = (
    "CONTAINS",
    "CALLS",
    "READS",
    "WRITES",
    "DEPENDS_ON",
    "IMPLEMENTS",
    "USES",
)


@dataclass(frozen=True)
class NodeSpec:
    """Definition of a single node in the sample enterprise graph."""

    id: str
    label: str
    properties: dict[str, Any]


@dataclass(frozen=True)
class RelationshipSpec:
    """Definition of a single directed relationship in the sample enterprise graph."""

    source_id: str
    source_label: str
    rel_type: str
    target_id: str
    target_label: str
    properties: dict[str, Any]

    @property
    def stable_id(self) -> str:
        return f"{self.source_id}--{self.rel_type}--{self.target_id}"


@dataclass
class SeedReport:
    """Summary of constraints, nodes, relationships, and live verification counts."""

    database: Optional[str]
    constraints_ensured: int
    constraints_added: int
    nodes_total_spec: int
    nodes_created: int
    nodes_matched: int
    relationships_total_spec: int
    relationships_created: int
    relationships_matched: int
    properties_set: int
    node_counts_by_label: dict[str, int]
    relationship_counts_by_type: dict[str, int]
    elapsed_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "database": self.database,
            "constraints_ensured": self.constraints_ensured,
            "constraints_added": self.constraints_added,
            "nodes_total_spec": self.nodes_total_spec,
            "nodes_created": self.nodes_created,
            "nodes_matched": self.nodes_matched,
            "relationships_total_spec": self.relationships_total_spec,
            "relationships_created": self.relationships_created,
            "relationships_matched": self.relationships_matched,
            "properties_set": self.properties_set,
            "node_counts_by_label": self.node_counts_by_label,
            "relationship_counts_by_type": self.relationship_counts_by_type,
            "elapsed_ms": self.elapsed_ms,
        }


def build_enterprise_dataset() -> tuple[list[NodeSpec], list[RelationshipSpec]]:
    """Construct the 75-node realistic COBOL/banking enterprise knowledge graph."""
    nodes: list[NodeSpec] = [
        # --- Level 1: Applications (4) ---
        NodeSpec(
            id="app:core-banking",
            label="Application",
            properties={
                "name": "Customer & Account Core",
                "domain": "Core Banking",
                "owner": "Core Systems Team",
                "criticality": "TIER-1",
                "description": "Manages customer master profiles, risk tiers, and account balance state.",
            },
        ),
        NodeSpec(
            id="app:billing-engine",
            label="Application",
            properties={
                "name": "Billing & Fee Engine",
                "domain": "Revenue & Billing",
                "owner": "Billing Operations",
                "criticality": "TIER-1",
                "description": "Calculates monthly invoices, grace periods, late fees, and customer statements.",
            },
        ),
        NodeSpec(
            id="app:loan-servicing",
            label="Application",
            properties={
                "name": "Loan Servicing",
                "domain": "Lending",
                "owner": "Credit Systems Team",
                "criticality": "TIER-1",
                "description": "Processes loan interest accrual, penalty APR adjustments, and delinquency flags.",
            },
        ),
        NodeSpec(
            id="app:payment-clearing",
            label="Application",
            properties={
                "name": "Payment Clearing & Settlement",
                "domain": "Payments",
                "owner": "Payments Platform",
                "criticality": "TIER-1",
                "description": "Applies inbound payments against fees/principal and generates audit reconciliations.",
            },
        ),
        # --- Level 2: COBOL Programs (10) ---
        NodeSpec(
            id="prog:CUSTMNT",
            label="Program",
            properties={
                "name": "CUSTMNT",
                "language": "COBOL",
                "file_path": "src/core/CUSTMNT.cbl",
                "criticality": "HIGH",
                "description": "Retrieves and maintains customer profile tier and fee-exemption status.",
            },
        ),
        NodeSpec(
            id="prog:ACCTVAL",
            label="Program",
            properties={
                "name": "ACCTVAL",
                "language": "COBOL",
                "file_path": "src/core/ACCTVAL.cbl",
                "criticality": "CRITICAL",
                "description": "Validates account existence, balance standing, and dormant status blocks.",
            },
        ),
        NodeSpec(
            id="prog:BILLCALC",
            label="Program",
            properties={
                "name": "BILLCALC",
                "language": "COBOL",
                "file_path": "src/billing/BILLCALC.cbl",
                "criticality": "CRITICAL",
                "description": "Core COBOL billing module computing overdue penalties and fee caps.",
            },
        ),
        NodeSpec(
            id="prog:FEEPOST",
            label="Program",
            properties={
                "name": "FEEPOST",
                "language": "COBOL",
                "file_path": "src/billing/FEEPOST.cbl",
                "criticality": "HIGH",
                "description": "Posts assessed late fees to invoice headers and audit logs.",
            },
        ),
        NodeSpec(
            id="prog:STMTGEN",
            label="Program",
            properties={
                "name": "STMTGEN",
                "language": "COBOL",
                "file_path": "src/billing/STMTGEN.cbl",
                "criticality": "MEDIUM",
                "description": "Formats monthly customer statements including balance, interest, and late fees.",
            },
        ),
        NodeSpec(
            id="prog:LOANPROC",
            label="Program",
            properties={
                "name": "LOANPROC",
                "language": "COBOL",
                "file_path": "src/loans/LOANPROC.cbl",
                "criticality": "CRITICAL",
                "description": "Nightly batch driver orchestrating loan interest and delinquency evaluation.",
            },
        ),
        NodeSpec(
            id="prog:INTCALC",
            label="Program",
            properties={
                "name": "INTCALC",
                "language": "COBOL",
                "file_path": "src/loans/INTCALC.cbl",
                "criticality": "HIGH",
                "description": "Calculates daily accrued interest and penalty APR rates for delinquent loans.",
            },
        ),
        NodeSpec(
            id="prog:DELINQCHK",
            label="Program",
            properties={
                "name": "DELINQCHK",
                "language": "COBOL",
                "file_path": "src/loans/DELINQCHK.cbl",
                "criticality": "HIGH",
                "description": "Evaluates overdue invoice ages and escalates loan delinquency stages.",
            },
        ),
        NodeSpec(
            id="prog:PAYPOST",
            label="Program",
            properties={
                "name": "PAYPOST",
                "language": "COBOL",
                "file_path": "src/payments/PAYPOST.cbl",
                "criticality": "CRITICAL",
                "description": "Applies inbound payments to fees first and remaining principal balances.",
            },
        ),
        NodeSpec(
            id="prog:RECONBAT",
            label="Program",
            properties={
                "name": "RECONBAT",
                "language": "COBOL",
                "file_path": "src/payments/RECONBAT.cbl",
                "criticality": "HIGH",
                "description": "End-of-day batch program reconciling payment transactions against ledger totals.",
            },
        ),
        # --- Level 3: Functions / COBOL Paragraphs (16) ---
        NodeSpec(
            id="fn:CUSTMNT:FETCH-CUST-TIER",
            label="Function",
            properties={
                "name": "FETCH-CUST-TIER",
                "program_name": "CUSTMNT",
                "line_start": 110,
                "description": "Reads customer risk tier and waiver exemption flag.",
            },
        ),
        NodeSpec(
            id="fn:ACCTVAL:VALIDATE-ACCT",
            label="Function",
            properties={
                "name": "VALIDATE-ACCT",
                "program_name": "ACCTVAL",
                "line_start": 95,
                "description": "Validates account number and active balance standing.",
            },
        ),
        NodeSpec(
            id="fn:ACCTVAL:CHECK-STATUS",
            label="Function",
            properties={
                "name": "CHECK-STATUS",
                "program_name": "ACCTVAL",
                "line_start": 180,
                "description": "Blocks transactions on dormant or frozen accounts.",
            },
        ),
        NodeSpec(
            id="fn:BILLCALC:CHECK-GRACE-PERIOD",
            label="Function",
            properties={
                "name": "CHECK-GRACE-PERIOD",
                "program_name": "BILLCALC",
                "line_start": 140,
                "description": "Determines whether overdue days fall inside the grace period window.",
            },
        ),
        NodeSpec(
            id="fn:BILLCALC:CALC-LATE-FEE",
            label="Function",
            properties={
                "name": "CALC-LATE-FEE",
                "program_name": "BILLCALC",
                "line_start": 215,
                "description": "Computes overdue fee amount based on days overdue, tier, and balance.",
            },
        ),
        NodeSpec(
            id="fn:BILLCALC:APPLY-FEE-CAP",
            label="Function",
            properties={
                "name": "APPLY-FEE-CAP",
                "program_name": "BILLCALC",
                "line_start": 295,
                "description": "Clamps computed late fee against monthly regulatory maximum cap.",
            },
        ),
        NodeSpec(
            id="fn:FEEPOST:POST-FEE-LEDGER",
            label="Function",
            properties={
                "name": "POST-FEE-LEDGER",
                "program_name": "FEEPOST",
                "line_start": 130,
                "description": "Persists assessed late fees to INVOICE_HEADER and emits an audit event.",
            },
        ),
        NodeSpec(
            id="fn:STMTGEN:BUILD-STMT-LINES",
            label="Function",
            properties={
                "name": "BUILD-STMT-LINES",
                "program_name": "STMTGEN",
                "line_start": 210,
                "description": "Aggregates account balance, accrued interest, and late fee line items.",
            },
        ),
        NodeSpec(
            id="fn:LOANPROC:EVAL-LOAN-RISK",
            label="Function",
            properties={
                "name": "EVAL-LOAN-RISK",
                "program_name": "LOANPROC",
                "line_start": 125,
                "description": "Coordinates customer tier lookup and delinquency stage checks.",
            },
        ),
        NodeSpec(
            id="fn:INTCALC:CALC-ACCRUED-INT",
            label="Function",
            properties={
                "name": "CALC-ACCRUED-INT",
                "program_name": "INTCALC",
                "line_start": 105,
                "description": "Computes daily accrued interest from balance and current interest rate.",
            },
        ),
        NodeSpec(
            id="fn:INTCALC:CALC-PENALTY-APR",
            label="Function",
            properties={
                "name": "CALC-PENALTY-APR",
                "program_name": "INTCALC",
                "line_start": 220,
                "description": "Applies penalty APR surcharge when loan enters escalated delinquency.",
            },
        ),
        NodeSpec(
            id="fn:DELINQCHK:FLAG-DELINQUENT",
            label="Function",
            properties={
                "name": "FLAG-DELINQUENT",
                "program_name": "DELINQCHK",
                "line_start": 150,
                "description": "Updates loan delinquency stage when overdue threshold exceeds 30 days.",
            },
        ),
        NodeSpec(
            id="fn:PAYPOST:APPLY-PAYMENT",
            label="Function",
            properties={
                "name": "APPLY-PAYMENT",
                "program_name": "PAYPOST",
                "line_start": 115,
                "description": "Applies inbound payment amount to outstanding late fees before principal.",
            },
        ),
        NodeSpec(
            id="fn:PAYPOST:ALLOCATE-PRINCIPAL",
            label="Function",
            properties={
                "name": "ALLOCATE-PRINCIPAL",
                "program_name": "PAYPOST",
                "line_start": 230,
                "description": "Reduces account current balance by remaining payment allocation.",
            },
        ),
        NodeSpec(
            id="fn:RECONBAT:RECONCILE-TXN",
            label="Function",
            properties={
                "name": "RECONCILE-TXN",
                "program_name": "RECONBAT",
                "line_start": 145,
                "description": "Compares settled payment transactions with balance adjustments.",
            },
        ),
        NodeSpec(
            id="fn:RECONBAT:EMIT-AUDIT-ROW",
            label="Function",
            properties={
                "name": "EMIT-AUDIT-ROW",
                "program_name": "RECONBAT",
                "line_start": 260,
                "description": "Writes reconciliation status codes into AUDIT_LEDGER.",
            },
        ),
        # --- Level 3: Variables (14) ---
        NodeSpec(
            id="var:WS-CUST-TIER",
            label="Variable",
            properties={
                "name": "WS-CUST-TIER",
                "data_type": "ALPHANUMERIC",
                "pic_clause": "PIC X(08)",
                "scope": "LINKAGE",
                "description": "Customer tier code (STANDARD, GOLD, VIP).",
            },
        ),
        NodeSpec(
            id="var:WS-ACCT-STATUS",
            label="Variable",
            properties={
                "name": "WS-ACCT-STATUS",
                "data_type": "ALPHANUMERIC",
                "pic_clause": "PIC X(10)",
                "scope": "LINKAGE",
                "description": "Account status flag (ACTIVE, DORMANT, FROZEN).",
            },
        ),
        NodeSpec(
            id="var:WS-DAYS-OVERDUE",
            label="Variable",
            properties={
                "name": "WS-DAYS-OVERDUE",
                "data_type": "NUMERIC",
                "pic_clause": "PIC 9(04)",
                "scope": "WORKING-STORAGE",
                "description": "Number of calendar days past invoice due date.",
            },
        ),
        NodeSpec(
            id="var:WS-GRACE-DAYS",
            label="Variable",
            properties={
                "name": "WS-GRACE-DAYS",
                "data_type": "NUMERIC",
                "pic_clause": "PIC 9(02)",
                "scope": "WORKING-STORAGE",
                "description": "Configured grace period days loaded from FEE_SCHEDULE.",
            },
        ),
        NodeSpec(
            id="var:WS-LATE-FEE-AMT",
            label="Variable",
            properties={
                "name": "WS-LATE-FEE-AMT",
                "data_type": "DECIMAL",
                "pic_clause": "PIC 9(07)V99",
                "scope": "LINKAGE",
                "description": "Computed late fee monetary amount before/after cap.",
            },
        ),
        NodeSpec(
            id="var:WS-MAX-FEE-CAP",
            label="Variable",
            properties={
                "name": "WS-MAX-FEE-CAP",
                "data_type": "DECIMAL",
                "pic_clause": "PIC 9(07)V99",
                "scope": "WORKING-STORAGE",
                "description": "Maximum allowed monthly late fee.",
            },
        ),
        NodeSpec(
            id="var:WS-BASE-BALANCE",
            label="Variable",
            properties={
                "name": "WS-BASE-BALANCE",
                "data_type": "DECIMAL",
                "pic_clause": "PIC S9(11)V99",
                "scope": "LINKAGE",
                "description": "Current balance carried in working storage during calculation.",
            },
        ),
        NodeSpec(
            id="var:WS-INT-RATE",
            label="Variable",
            properties={
                "name": "WS-INT-RATE",
                "data_type": "DECIMAL",
                "pic_clause": "PIC 9(02)V9(04)",
                "scope": "WORKING-STORAGE",
                "description": "Base annual percentage rate for a loan.",
            },
        ),
        NodeSpec(
            id="var:WS-PENALTY-APR",
            label="Variable",
            properties={
                "name": "WS-PENALTY-APR",
                "data_type": "DECIMAL",
                "pic_clause": "PIC 9(02)V9(04)",
                "scope": "WORKING-STORAGE",
                "description": "Escalated penalty interest rate applied to delinquent accounts.",
            },
        ),
        NodeSpec(
            id="var:WS-ACCRUED-INT",
            label="Variable",
            properties={
                "name": "WS-ACCRUED-INT",
                "data_type": "DECIMAL",
                "pic_clause": "PIC 9(09)V99",
                "scope": "WORKING-STORAGE",
                "description": "Accrued interest calculated for the current cycle.",
            },
        ),
        NodeSpec(
            id="var:WS-DELINQ-FLAG",
            label="Variable",
            properties={
                "name": "WS-DELINQ-FLAG",
                "data_type": "ALPHANUMERIC",
                "pic_clause": "PIC X(01)",
                "scope": "LINKAGE",
                "description": "Y/N delinquency indicator propagated between lending modules.",
            },
        ),
        NodeSpec(
            id="var:WS-PAYMENT-AMT",
            label="Variable",
            properties={
                "name": "WS-PAYMENT-AMT",
                "data_type": "DECIMAL",
                "pic_clause": "PIC 9(09)V99",
                "scope": "WORKING-STORAGE",
                "description": "Inbound customer payment transaction amount.",
            },
        ),
        NodeSpec(
            id="var:WS-REMAINING-BAL",
            label="Variable",
            properties={
                "name": "WS-REMAINING-BAL",
                "data_type": "DECIMAL",
                "pic_clause": "PIC S9(11)V99",
                "scope": "WORKING-STORAGE",
                "description": "Principal remainder after late fee waterfall allocation.",
            },
        ),
        NodeSpec(
            id="var:WS-RECON-DIFF",
            label="Variable",
            properties={
                "name": "WS-RECON-DIFF",
                "data_type": "DECIMAL",
                "pic_clause": "PIC S9(09)V99",
                "scope": "WORKING-STORAGE",
                "description": "Variance detected between posted payments and ledger balances.",
            },
        ),
        # --- Level 2: Database Tables (7) ---
        NodeSpec(
            id="tbl:CUSTOMER_MASTER",
            label="DatabaseTable",
            properties={
                "name": "CUSTOMER_MASTER",
                "schema_name": "CORE_BANK",
                "table_type": "MASTER",
                "description": "Authoritative customer identity, risk tier, and fee waiver metadata.",
            },
        ),
        NodeSpec(
            id="tbl:ACCOUNT_BALANCE",
            label="DatabaseTable",
            properties={
                "name": "ACCOUNT_BALANCE",
                "schema_name": "CORE_BANK",
                "table_type": "LEDGER",
                "description": "Real-time account balance and operational status table.",
            },
        ),
        NodeSpec(
            id="tbl:INVOICE_HEADER",
            label="DatabaseTable",
            properties={
                "name": "INVOICE_HEADER",
                "schema_name": "BILLING",
                "table_type": "TRANSACTION",
                "description": "Monthly billing invoice records including due dates and late fee charges.",
            },
        ),
        NodeSpec(
            id="tbl:FEE_SCHEDULE",
            label="DatabaseTable",
            properties={
                "name": "FEE_SCHEDULE",
                "schema_name": "BILLING",
                "table_type": "REFERENCE",
                "description": "Configurable grace period windows and maximum late fee caps.",
            },
        ),
        NodeSpec(
            id="tbl:LOAN_ACCOUNT",
            label="DatabaseTable",
            properties={
                "name": "LOAN_ACCOUNT",
                "schema_name": "LENDING",
                "table_type": "MASTER",
                "description": "Loan account terms, interest rates, and delinquency stage.",
            },
        ),
        NodeSpec(
            id="tbl:PAYMENT_TXN",
            label="DatabaseTable",
            properties={
                "name": "PAYMENT_TXN",
                "schema_name": "PAYMENTS",
                "table_type": "TRANSACTION",
                "description": "Inbound customer payment clearing transactions.",
            },
        ),
        NodeSpec(
            id="tbl:AUDIT_LEDGER",
            label="DatabaseTable",
            properties={
                "name": "AUDIT_LEDGER",
                "schema_name": "PAYMENTS",
                "table_type": "AUDIT",
                "description": "Immutable compliance and reconciliation event log.",
            },
        ),
        # --- Level 3: Table Fields (16) ---
        NodeSpec(
            id="fld:CUSTOMER_MASTER.CUST_ID",
            label="Field",
            properties={
                "name": "CUST_ID",
                "table_name": "CUSTOMER_MASTER",
                "data_type": "CHAR(12)",
                "nullable": False,
                "description": "Primary customer identifier.",
            },
        ),
        NodeSpec(
            id="fld:CUSTOMER_MASTER.RISK_TIER",
            label="Field",
            properties={
                "name": "RISK_TIER",
                "table_name": "CUSTOMER_MASTER",
                "data_type": "VARCHAR(16)",
                "nullable": False,
                "description": "Customer tier determining fee eligibility and credit scoring.",
            },
        ),
        NodeSpec(
            id="fld:CUSTOMER_MASTER.EXEMPT_FLAG",
            label="Field",
            properties={
                "name": "EXEMPT_FLAG",
                "table_name": "CUSTOMER_MASTER",
                "data_type": "CHAR(1)",
                "nullable": False,
                "description": "Indicates whether VIP late-fee waiver applies (Y/N).",
            },
        ),
        NodeSpec(
            id="fld:ACCOUNT_BALANCE.ACCT_NO",
            label="Field",
            properties={
                "name": "ACCT_NO",
                "table_name": "ACCOUNT_BALANCE",
                "data_type": "CHAR(16)",
                "nullable": False,
                "description": "Primary bank account number.",
            },
        ),
        NodeSpec(
            id="fld:ACCOUNT_BALANCE.CURRENT_BAL",
            label="Field",
            properties={
                "name": "CURRENT_BAL",
                "table_name": "ACCOUNT_BALANCE",
                "data_type": "DECIMAL(13,2)",
                "nullable": False,
                "description": "Current posted account principal balance.",
            },
        ),
        NodeSpec(
            id="fld:ACCOUNT_BALANCE.ACCT_STATUS",
            label="Field",
            properties={
                "name": "ACCT_STATUS",
                "table_name": "ACCOUNT_BALANCE",
                "data_type": "VARCHAR(12)",
                "nullable": False,
                "description": "Account lifecycle status (ACTIVE, DORMANT, FROZEN).",
            },
        ),
        NodeSpec(
            id="fld:INVOICE_HEADER.INVOICE_ID",
            label="Field",
            properties={
                "name": "INVOICE_ID",
                "table_name": "INVOICE_HEADER",
                "data_type": "CHAR(18)",
                "nullable": False,
                "description": "Unique billing invoice identifier.",
            },
        ),
        NodeSpec(
            id="fld:INVOICE_HEADER.DUE_DATE",
            label="Field",
            properties={
                "name": "DUE_DATE",
                "table_name": "INVOICE_HEADER",
                "data_type": "DATE",
                "nullable": False,
                "description": "Payment due date used to calculate overdue days.",
            },
        ),
        NodeSpec(
            id="fld:INVOICE_HEADER.LATE_FEE_AMT",
            label="Field",
            properties={
                "name": "LATE_FEE_AMT",
                "table_name": "INVOICE_HEADER",
                "data_type": "DECIMAL(9,2)",
                "nullable": False,
                "description": "Assessed late fee amount billed on the invoice.",
            },
        ),
        NodeSpec(
            id="fld:FEE_SCHEDULE.GRACE_DAYS",
            label="Field",
            properties={
                "name": "GRACE_DAYS",
                "table_name": "FEE_SCHEDULE",
                "data_type": "INTEGER",
                "nullable": False,
                "description": "Grace period duration in business days before late fees trigger.",
            },
        ),
        NodeSpec(
            id="fld:FEE_SCHEDULE.MAX_FEE_CAP",
            label="Field",
            properties={
                "name": "MAX_FEE_CAP",
                "table_name": "FEE_SCHEDULE",
                "data_type": "DECIMAL(9,2)",
                "nullable": False,
                "description": "Statutory ceiling on monthly late fee charges.",
            },
        ),
        NodeSpec(
            id="fld:LOAN_ACCOUNT.LOAN_ID",
            label="Field",
            properties={
                "name": "LOAN_ID",
                "table_name": "LOAN_ACCOUNT",
                "data_type": "CHAR(14)",
                "nullable": False,
                "description": "Unique loan contract identifier.",
            },
        ),
        NodeSpec(
            id="fld:LOAN_ACCOUNT.INTEREST_RATE",
            label="Field",
            properties={
                "name": "INTEREST_RATE",
                "table_name": "LOAN_ACCOUNT",
                "data_type": "DECIMAL(6,4)",
                "nullable": False,
                "description": "Active interest rate applied during nightly accrual.",
            },
        ),
        NodeSpec(
            id="fld:LOAN_ACCOUNT.DELINQ_STAGE",
            label="Field",
            properties={
                "name": "DELINQ_STAGE",
                "table_name": "LOAN_ACCOUNT",
                "data_type": "VARCHAR(16)",
                "nullable": False,
                "description": "Delinquency classification (CURRENT, STAGE_1, STAGE_2).",
            },
        ),
        NodeSpec(
            id="fld:PAYMENT_TXN.TXN_AMT",
            label="Field",
            properties={
                "name": "TXN_AMT",
                "table_name": "PAYMENT_TXN",
                "data_type": "DECIMAL(11,2)",
                "nullable": False,
                "description": "Gross monetary amount of an incoming payment.",
            },
        ),
        NodeSpec(
            id="fld:AUDIT_LEDGER.EVENT_CODE",
            label="Field",
            properties={
                "name": "EVENT_CODE",
                "table_name": "AUDIT_LEDGER",
                "data_type": "VARCHAR(24)",
                "nullable": False,
                "description": "Categorized compliance and reconciliation event code.",
            },
        ),
        # --- Level 2: Business Rules (8) ---
        NodeSpec(
            id="rule:BR-101",
            label="BusinessRule",
            properties={
                "name": "BR-101: Grace Period Eligibility (5 Business Days)",
                "rule_code": "BR-101",
                "severity": "HIGH",
                "category": "Billing Policy",
                "description": "No late fee may be assessed within the configured grace period after DUE_DATE.",
            },
        ),
        NodeSpec(
            id="rule:BR-102",
            label="BusinessRule",
            properties={
                "name": "BR-102: VIP Tier Late-Fee Waiver",
                "rule_code": "BR-102",
                "severity": "MEDIUM",
                "category": "Customer Retention",
                "description": "VIP customers with EXEMPT_FLAG='Y' receive an automatic late-fee waiver.",
            },
        ),
        NodeSpec(
            id="rule:BR-103",
            label="BusinessRule",
            properties={
                "name": "BR-103: Maximum Monthly Late-Fee Cap",
                "rule_code": "BR-103",
                "severity": "CRITICAL",
                "category": "Regulatory Compliance",
                "description": "Assessed invoice late fee must never exceed FEE_SCHEDULE.MAX_FEE_CAP.",
            },
        ),
        NodeSpec(
            id="rule:BR-104",
            label="BusinessRule",
            properties={
                "name": "BR-104: Overdue Invoice Penalty Calculation",
                "rule_code": "BR-104",
                "severity": "HIGH",
                "category": "Billing Policy",
                "description": "Invoices past grace period incur a tiered fee written to LATE_FEE_AMT.",
            },
        ),
        NodeSpec(
            id="rule:BR-201",
            label="BusinessRule",
            properties={
                "name": "BR-201: Dormant Account Transaction Block",
                "rule_code": "BR-201",
                "severity": "CRITICAL",
                "category": "Risk & Controls",
                "description": "Posting fees or payments against DORMANT/FROZEN accounts must be rejected.",
            },
        ),
        NodeSpec(
            id="rule:BR-202",
            label="BusinessRule",
            properties={
                "name": "BR-202: Delinquency Escalation Threshold (30 Days)",
                "rule_code": "BR-202",
                "severity": "HIGH",
                "category": "Credit Risk",
                "description": "Accounts overdue 30+ days escalate DELINQ_STAGE and trigger penalty APR.",
            },
        ),
        NodeSpec(
            id="rule:BR-203",
            label="BusinessRule",
            properties={
                "name": "BR-203: Penalty APR Adjustment Rule",
                "rule_code": "BR-203",
                "severity": "CRITICAL",
                "category": "Regulatory Compliance",
                "description": "Escalated delinquent loans apply penalty APR surcharge to INTEREST_RATE.",
            },
        ),
        NodeSpec(
            id="rule:BR-301",
            label="BusinessRule",
            properties={
                "name": "BR-301: Payment Allocation Waterfall (Fees First)",
                "rule_code": "BR-301",
                "severity": "HIGH",
                "category": "Payments Policy",
                "description": "Inbound payments satisfy LATE_FEE_AMT before reducing CURRENT_BAL principal.",
            },
        ),
    ]

    relationships: list[RelationshipSpec] = [
        # =====================================================================
        # 1. HIERARCHY (CONTAINS)
        # =====================================================================
        # Application -> Program
        RelationshipSpec("app:core-banking", "Application", "CONTAINS", "prog:CUSTMNT", "Program", {}),
        RelationshipSpec("app:core-banking", "Application", "CONTAINS", "prog:ACCTVAL", "Program", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "prog:BILLCALC", "Program", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "prog:FEEPOST", "Program", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "prog:STMTGEN", "Program", {}),
        RelationshipSpec("app:loan-servicing", "Application", "CONTAINS", "prog:LOANPROC", "Program", {}),
        RelationshipSpec("app:loan-servicing", "Application", "CONTAINS", "prog:INTCALC", "Program", {}),
        RelationshipSpec("app:loan-servicing", "Application", "CONTAINS", "prog:DELINQCHK", "Program", {}),
        RelationshipSpec("app:payment-clearing", "Application", "CONTAINS", "prog:PAYPOST", "Program", {}),
        RelationshipSpec("app:payment-clearing", "Application", "CONTAINS", "prog:RECONBAT", "Program", {}),
        # Application -> DatabaseTable
        RelationshipSpec("app:core-banking", "Application", "CONTAINS", "tbl:CUSTOMER_MASTER", "DatabaseTable", {}),
        RelationshipSpec("app:core-banking", "Application", "CONTAINS", "tbl:ACCOUNT_BALANCE", "DatabaseTable", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "tbl:INVOICE_HEADER", "DatabaseTable", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "tbl:FEE_SCHEDULE", "DatabaseTable", {}),
        RelationshipSpec("app:loan-servicing", "Application", "CONTAINS", "tbl:LOAN_ACCOUNT", "DatabaseTable", {}),
        RelationshipSpec("app:payment-clearing", "Application", "CONTAINS", "tbl:PAYMENT_TXN", "DatabaseTable", {}),
        RelationshipSpec("app:payment-clearing", "Application", "CONTAINS", "tbl:AUDIT_LEDGER", "DatabaseTable", {}),
        # Application -> BusinessRule
        RelationshipSpec("app:core-banking", "Application", "CONTAINS", "rule:BR-201", "BusinessRule", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "rule:BR-101", "BusinessRule", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "rule:BR-102", "BusinessRule", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "rule:BR-103", "BusinessRule", {}),
        RelationshipSpec("app:billing-engine", "Application", "CONTAINS", "rule:BR-104", "BusinessRule", {}),
        RelationshipSpec("app:loan-servicing", "Application", "CONTAINS", "rule:BR-202", "BusinessRule", {}),
        RelationshipSpec("app:loan-servicing", "Application", "CONTAINS", "rule:BR-203", "BusinessRule", {}),
        RelationshipSpec("app:payment-clearing", "Application", "CONTAINS", "rule:BR-301", "BusinessRule", {}),
        # Program -> Function
        RelationshipSpec("prog:CUSTMNT", "Program", "CONTAINS", "fn:CUSTMNT:FETCH-CUST-TIER", "Function", {}),
        RelationshipSpec("prog:ACCTVAL", "Program", "CONTAINS", "fn:ACCTVAL:VALIDATE-ACCT", "Function", {}),
        RelationshipSpec("prog:ACCTVAL", "Program", "CONTAINS", "fn:ACCTVAL:CHECK-STATUS", "Function", {}),
        RelationshipSpec("prog:BILLCALC", "Program", "CONTAINS", "fn:BILLCALC:CHECK-GRACE-PERIOD", "Function", {}),
        RelationshipSpec("prog:BILLCALC", "Program", "CONTAINS", "fn:BILLCALC:CALC-LATE-FEE", "Function", {}),
        RelationshipSpec("prog:BILLCALC", "Program", "CONTAINS", "fn:BILLCALC:APPLY-FEE-CAP", "Function", {}),
        RelationshipSpec("prog:FEEPOST", "Program", "CONTAINS", "fn:FEEPOST:POST-FEE-LEDGER", "Function", {}),
        RelationshipSpec("prog:STMTGEN", "Program", "CONTAINS", "fn:STMTGEN:BUILD-STMT-LINES", "Function", {}),
        RelationshipSpec("prog:LOANPROC", "Program", "CONTAINS", "fn:LOANPROC:EVAL-LOAN-RISK", "Function", {}),
        RelationshipSpec("prog:INTCALC", "Program", "CONTAINS", "fn:INTCALC:CALC-ACCRUED-INT", "Function", {}),
        RelationshipSpec("prog:INTCALC", "Program", "CONTAINS", "fn:INTCALC:CALC-PENALTY-APR", "Function", {}),
        RelationshipSpec("prog:DELINQCHK", "Program", "CONTAINS", "fn:DELINQCHK:FLAG-DELINQUENT", "Function", {}),
        RelationshipSpec("prog:PAYPOST", "Program", "CONTAINS", "fn:PAYPOST:APPLY-PAYMENT", "Function", {}),
        RelationshipSpec("prog:PAYPOST", "Program", "CONTAINS", "fn:PAYPOST:ALLOCATE-PRINCIPAL", "Function", {}),
        RelationshipSpec("prog:RECONBAT", "Program", "CONTAINS", "fn:RECONBAT:RECONCILE-TXN", "Function", {}),
        RelationshipSpec("prog:RECONBAT", "Program", "CONTAINS", "fn:RECONBAT:EMIT-AUDIT-ROW", "Function", {}),
        # DatabaseTable -> Field
        RelationshipSpec("tbl:CUSTOMER_MASTER", "DatabaseTable", "CONTAINS", "fld:CUSTOMER_MASTER.CUST_ID", "Field", {}),
        RelationshipSpec("tbl:CUSTOMER_MASTER", "DatabaseTable", "CONTAINS", "fld:CUSTOMER_MASTER.RISK_TIER", "Field", {}),
        RelationshipSpec("tbl:CUSTOMER_MASTER", "DatabaseTable", "CONTAINS", "fld:CUSTOMER_MASTER.EXEMPT_FLAG", "Field", {}),
        RelationshipSpec("tbl:ACCOUNT_BALANCE", "DatabaseTable", "CONTAINS", "fld:ACCOUNT_BALANCE.ACCT_NO", "Field", {}),
        RelationshipSpec("tbl:ACCOUNT_BALANCE", "DatabaseTable", "CONTAINS", "fld:ACCOUNT_BALANCE.CURRENT_BAL", "Field", {}),
        RelationshipSpec("tbl:ACCOUNT_BALANCE", "DatabaseTable", "CONTAINS", "fld:ACCOUNT_BALANCE.ACCT_STATUS", "Field", {}),
        RelationshipSpec("tbl:INVOICE_HEADER", "DatabaseTable", "CONTAINS", "fld:INVOICE_HEADER.INVOICE_ID", "Field", {}),
        RelationshipSpec("tbl:INVOICE_HEADER", "DatabaseTable", "CONTAINS", "fld:INVOICE_HEADER.DUE_DATE", "Field", {}),
        RelationshipSpec("tbl:INVOICE_HEADER", "DatabaseTable", "CONTAINS", "fld:INVOICE_HEADER.LATE_FEE_AMT", "Field", {}),
        RelationshipSpec("tbl:FEE_SCHEDULE", "DatabaseTable", "CONTAINS", "fld:FEE_SCHEDULE.GRACE_DAYS", "Field", {}),
        RelationshipSpec("tbl:FEE_SCHEDULE", "DatabaseTable", "CONTAINS", "fld:FEE_SCHEDULE.MAX_FEE_CAP", "Field", {}),
        RelationshipSpec("tbl:LOAN_ACCOUNT", "DatabaseTable", "CONTAINS", "fld:LOAN_ACCOUNT.LOAN_ID", "Field", {}),
        RelationshipSpec("tbl:LOAN_ACCOUNT", "DatabaseTable", "CONTAINS", "fld:LOAN_ACCOUNT.INTEREST_RATE", "Field", {}),
        RelationshipSpec("tbl:LOAN_ACCOUNT", "DatabaseTable", "CONTAINS", "fld:LOAN_ACCOUNT.DELINQ_STAGE", "Field", {}),
        RelationshipSpec("tbl:PAYMENT_TXN", "DatabaseTable", "CONTAINS", "fld:PAYMENT_TXN.TXN_AMT", "Field", {}),
        RelationshipSpec("tbl:AUDIT_LEDGER", "DatabaseTable", "CONTAINS", "fld:AUDIT_LEDGER.EVENT_CODE", "Field", {}),

        # =====================================================================
        # 2. APPLICATION-LEVEL DEPENDENCIES (DEPENDS_ON)
        # =====================================================================
        RelationshipSpec("app:billing-engine", "Application", "DEPENDS_ON", "app:core-banking", "Application", {"reason": "Customer tier & balance lookup"}),
        RelationshipSpec("app:loan-servicing", "Application", "DEPENDS_ON", "app:core-banking", "Application", {"reason": "Account standing & risk profile"}),
        RelationshipSpec("app:loan-servicing", "Application", "DEPENDS_ON", "app:billing-engine", "Application", {"reason": "Overdue invoice fee status"}),
        RelationshipSpec("app:payment-clearing", "Application", "DEPENDS_ON", "app:core-banking", "Application", {"reason": "Account status & balance update"}),
        RelationshipSpec("app:payment-clearing", "Application", "DEPENDS_ON", "app:billing-engine", "Application", {"reason": "Late fee settlement priority"}),

        # =====================================================================
        # 3. PROGRAM & FUNCTION CALL CHAINS (CALLS)
        # =====================================================================
        RelationshipSpec("prog:BILLCALC", "Program", "CALLS", "prog:CUSTMNT", "Program", {"call_type": "STATIC"}),
        RelationshipSpec("prog:BILLCALC", "Program", "CALLS", "prog:ACCTVAL", "Program", {"call_type": "STATIC"}),
        RelationshipSpec("prog:FEEPOST", "Program", "CALLS", "prog:BILLCALC", "Program", {"call_type": "STATIC"}),
        RelationshipSpec("prog:FEEPOST", "Program", "CALLS", "prog:ACCTVAL", "Program", {"call_type": "STATIC"}),
        RelationshipSpec("prog:STMTGEN", "Program", "CALLS", "prog:BILLCALC", "Program", {"call_type": "DYNAMIC"}),
        RelationshipSpec("prog:LOANPROC", "Program", "CALLS", "prog:INTCALC", "Program", {"call_type": "STATIC"}),
        RelationshipSpec("prog:LOANPROC", "Program", "CALLS", "prog:DELINQCHK", "Program", {"call_type": "STATIC"}),
        RelationshipSpec("prog:LOANPROC", "Program", "CALLS", "prog:CUSTMNT", "Program", {"call_type": "STATIC"}),
        RelationshipSpec("prog:DELINQCHK", "Program", "CALLS", "prog:BILLCALC", "Program", {"call_type": "DYNAMIC"}),
        RelationshipSpec("prog:PAYPOST", "Program", "CALLS", "prog:ACCTVAL", "Program", {"call_type": "STATIC"}),
        RelationshipSpec("prog:RECONBAT", "Program", "CALLS", "prog:PAYPOST", "Program", {"call_type": "STATIC"}),
        # Function -> Function calls
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "CALLS", "fn:BILLCALC:CHECK-GRACE-PERIOD", "Function", {"call_type": "PERFORM"}),
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "CALLS", "fn:BILLCALC:APPLY-FEE-CAP", "Function", {"call_type": "PERFORM"}),
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "CALLS", "fn:CUSTMNT:FETCH-CUST-TIER", "Function", {"call_type": "CALL"}),
        RelationshipSpec("fn:FEEPOST:POST-FEE-LEDGER", "Function", "CALLS", "fn:BILLCALC:CALC-LATE-FEE", "Function", {"call_type": "CALL"}),
        RelationshipSpec("fn:FEEPOST:POST-FEE-LEDGER", "Function", "CALLS", "fn:ACCTVAL:CHECK-STATUS", "Function", {"call_type": "CALL"}),
        RelationshipSpec("fn:LOANPROC:EVAL-LOAN-RISK", "Function", "CALLS", "fn:CUSTMNT:FETCH-CUST-TIER", "Function", {"call_type": "CALL"}),
        RelationshipSpec("fn:LOANPROC:EVAL-LOAN-RISK", "Function", "CALLS", "fn:DELINQCHK:FLAG-DELINQUENT", "Function", {"call_type": "CALL"}),
        RelationshipSpec("fn:INTCALC:CALC-PENALTY-APR", "Function", "CALLS", "fn:INTCALC:CALC-ACCRUED-INT", "Function", {"call_type": "PERFORM"}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "CALLS", "fn:ACCTVAL:VALIDATE-ACCT", "Function", {"call_type": "CALL"}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "CALLS", "fn:PAYPOST:ALLOCATE-PRINCIPAL", "Function", {"call_type": "PERFORM"}),
        RelationshipSpec("fn:RECONBAT:RECONCILE-TXN", "Function", "CALLS", "fn:RECONBAT:EMIT-AUDIT-ROW", "Function", {"call_type": "PERFORM"}),

        # =====================================================================
        # 4. DATA READS & WRITES (READS, WRITES)
        # =====================================================================
        # Program -> DatabaseTable
        RelationshipSpec("prog:CUSTMNT", "Program", "READS", "tbl:CUSTOMER_MASTER", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:ACCTVAL", "Program", "READS", "tbl:ACCOUNT_BALANCE", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:BILLCALC", "Program", "READS", "tbl:INVOICE_HEADER", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:BILLCALC", "Program", "READS", "tbl:FEE_SCHEDULE", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:FEEPOST", "Program", "WRITES", "tbl:INVOICE_HEADER", "DatabaseTable", {"operation": "UPDATE"}),
        RelationshipSpec("prog:FEEPOST", "Program", "WRITES", "tbl:AUDIT_LEDGER", "DatabaseTable", {"operation": "INSERT"}),
        RelationshipSpec("prog:STMTGEN", "Program", "READS", "tbl:INVOICE_HEADER", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:STMTGEN", "Program", "READS", "tbl:ACCOUNT_BALANCE", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:LOANPROC", "Program", "READS", "tbl:LOAN_ACCOUNT", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:INTCALC", "Program", "WRITES", "tbl:LOAN_ACCOUNT", "DatabaseTable", {"operation": "UPDATE"}),
        RelationshipSpec("prog:DELINQCHK", "Program", "READS", "tbl:INVOICE_HEADER", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:DELINQCHK", "Program", "WRITES", "tbl:LOAN_ACCOUNT", "DatabaseTable", {"operation": "UPDATE"}),
        RelationshipSpec("prog:PAYPOST", "Program", "READS", "tbl:PAYMENT_TXN", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:PAYPOST", "Program", "WRITES", "tbl:INVOICE_HEADER", "DatabaseTable", {"operation": "UPDATE"}),
        RelationshipSpec("prog:PAYPOST", "Program", "WRITES", "tbl:ACCOUNT_BALANCE", "DatabaseTable", {"operation": "UPDATE"}),
        RelationshipSpec("prog:RECONBAT", "Program", "READS", "tbl:PAYMENT_TXN", "DatabaseTable", {"operation": "SELECT"}),
        RelationshipSpec("prog:RECONBAT", "Program", "WRITES", "tbl:AUDIT_LEDGER", "DatabaseTable", {"operation": "INSERT"}),
        # Function -> Field
        RelationshipSpec("fn:CUSTMNT:FETCH-CUST-TIER", "Function", "READS", "fld:CUSTOMER_MASTER.RISK_TIER", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:CUSTMNT:FETCH-CUST-TIER", "Function", "READS", "fld:CUSTOMER_MASTER.EXEMPT_FLAG", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:ACCTVAL:VALIDATE-ACCT", "Function", "READS", "fld:ACCOUNT_BALANCE.CURRENT_BAL", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:ACCTVAL:CHECK-STATUS", "Function", "READS", "fld:ACCOUNT_BALANCE.ACCT_STATUS", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:BILLCALC:CHECK-GRACE-PERIOD", "Function", "READS", "fld:INVOICE_HEADER.DUE_DATE", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:BILLCALC:CHECK-GRACE-PERIOD", "Function", "READS", "fld:FEE_SCHEDULE.GRACE_DAYS", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:BILLCALC:APPLY-FEE-CAP", "Function", "READS", "fld:FEE_SCHEDULE.MAX_FEE_CAP", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:FEEPOST:POST-FEE-LEDGER", "Function", "WRITES", "fld:INVOICE_HEADER.LATE_FEE_AMT", "Field", {"operation": "UPDATE"}),
        RelationshipSpec("fn:FEEPOST:POST-FEE-LEDGER", "Function", "WRITES", "fld:AUDIT_LEDGER.EVENT_CODE", "Field", {"operation": "INSERT"}),
        RelationshipSpec("fn:STMTGEN:BUILD-STMT-LINES", "Function", "READS", "fld:INVOICE_HEADER.LATE_FEE_AMT", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:STMTGEN:BUILD-STMT-LINES", "Function", "READS", "fld:ACCOUNT_BALANCE.CURRENT_BAL", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:INTCALC:CALC-ACCRUED-INT", "Function", "READS", "fld:LOAN_ACCOUNT.INTEREST_RATE", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:INTCALC:CALC-PENALTY-APR", "Function", "WRITES", "fld:LOAN_ACCOUNT.INTEREST_RATE", "Field", {"operation": "UPDATE"}),
        RelationshipSpec("fn:DELINQCHK:FLAG-DELINQUENT", "Function", "READS", "fld:INVOICE_HEADER.DUE_DATE", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:DELINQCHK:FLAG-DELINQUENT", "Function", "WRITES", "fld:LOAN_ACCOUNT.DELINQ_STAGE", "Field", {"operation": "UPDATE"}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "READS", "fld:PAYMENT_TXN.TXN_AMT", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "READS", "fld:INVOICE_HEADER.LATE_FEE_AMT", "Field", {"operation": "SELECT"}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "WRITES", "fld:INVOICE_HEADER.LATE_FEE_AMT", "Field", {"operation": "UPDATE"}),
        RelationshipSpec("fn:PAYPOST:ALLOCATE-PRINCIPAL", "Function", "WRITES", "fld:ACCOUNT_BALANCE.CURRENT_BAL", "Field", {"operation": "UPDATE"}),
        RelationshipSpec("fn:RECONBAT:EMIT-AUDIT-ROW", "Function", "WRITES", "fld:AUDIT_LEDGER.EVENT_CODE", "Field", {"operation": "INSERT"}),

        # =====================================================================
        # 5. VARIABLE USAGE (USES)
        # =====================================================================
        RelationshipSpec("fn:CUSTMNT:FETCH-CUST-TIER", "Function", "USES", "var:WS-CUST-TIER", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:ACCTVAL:CHECK-STATUS", "Function", "USES", "var:WS-ACCT-STATUS", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:ACCTVAL:VALIDATE-ACCT", "Function", "USES", "var:WS-BASE-BALANCE", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:BILLCALC:CHECK-GRACE-PERIOD", "Function", "USES", "var:WS-DAYS-OVERDUE", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:BILLCALC:CHECK-GRACE-PERIOD", "Function", "USES", "var:WS-GRACE-DAYS", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "USES", "var:WS-CUST-TIER", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "USES", "var:WS-DAYS-OVERDUE", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "USES", "var:WS-GRACE-DAYS", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "USES", "var:WS-LATE-FEE-AMT", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:BILLCALC:APPLY-FEE-CAP", "Function", "USES", "var:WS-MAX-FEE-CAP", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:BILLCALC:APPLY-FEE-CAP", "Function", "USES", "var:WS-LATE-FEE-AMT", "Variable", {"access_mode": "READ_WRITE"}),
        RelationshipSpec("fn:FEEPOST:POST-FEE-LEDGER", "Function", "USES", "var:WS-LATE-FEE-AMT", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:FEEPOST:POST-FEE-LEDGER", "Function", "USES", "var:WS-ACCT-STATUS", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:INTCALC:CALC-ACCRUED-INT", "Function", "USES", "var:WS-INT-RATE", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:INTCALC:CALC-ACCRUED-INT", "Function", "USES", "var:WS-BASE-BALANCE", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:INTCALC:CALC-ACCRUED-INT", "Function", "USES", "var:WS-ACCRUED-INT", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:INTCALC:CALC-PENALTY-APR", "Function", "USES", "var:WS-DELINQ-FLAG", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:INTCALC:CALC-PENALTY-APR", "Function", "USES", "var:WS-PENALTY-APR", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:DELINQCHK:FLAG-DELINQUENT", "Function", "USES", "var:WS-DAYS-OVERDUE", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:DELINQCHK:FLAG-DELINQUENT", "Function", "USES", "var:WS-DELINQ-FLAG", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "USES", "var:WS-PAYMENT-AMT", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "USES", "var:WS-LATE-FEE-AMT", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "USES", "var:WS-REMAINING-BAL", "Variable", {"access_mode": "WRITE"}),
        RelationshipSpec("fn:PAYPOST:ALLOCATE-PRINCIPAL", "Function", "USES", "var:WS-REMAINING-BAL", "Variable", {"access_mode": "READ"}),
        RelationshipSpec("fn:RECONBAT:RECONCILE-TXN", "Function", "USES", "var:WS-RECON-DIFF", "Variable", {"access_mode": "WRITE"}),

        # =====================================================================
        # 6. BUSINESS RULE IMPLEMENTATION & DEPENDENCIES (IMPLEMENTS, DEPENDS_ON)
        # =====================================================================
        RelationshipSpec("fn:BILLCALC:CHECK-GRACE-PERIOD", "Function", "IMPLEMENTS", "rule:BR-101", "BusinessRule", {}),
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "IMPLEMENTS", "rule:BR-102", "BusinessRule", {}),
        RelationshipSpec("fn:BILLCALC:APPLY-FEE-CAP", "Function", "IMPLEMENTS", "rule:BR-103", "BusinessRule", {}),
        RelationshipSpec("fn:BILLCALC:CALC-LATE-FEE", "Function", "IMPLEMENTS", "rule:BR-104", "BusinessRule", {}),
        RelationshipSpec("fn:ACCTVAL:CHECK-STATUS", "Function", "IMPLEMENTS", "rule:BR-201", "BusinessRule", {}),
        RelationshipSpec("fn:DELINQCHK:FLAG-DELINQUENT", "Function", "IMPLEMENTS", "rule:BR-202", "BusinessRule", {}),
        RelationshipSpec("fn:INTCALC:CALC-PENALTY-APR", "Function", "IMPLEMENTS", "rule:BR-203", "BusinessRule", {}),
        RelationshipSpec("fn:PAYPOST:APPLY-PAYMENT", "Function", "IMPLEMENTS", "rule:BR-301", "BusinessRule", {}),
        # BusinessRule -> Field / BusinessRule / Table dependencies
        RelationshipSpec("rule:BR-101", "BusinessRule", "DEPENDS_ON", "fld:FEE_SCHEDULE.GRACE_DAYS", "Field", {"reason": "Grace threshold source"}),
        RelationshipSpec("rule:BR-101", "BusinessRule", "DEPENDS_ON", "fld:INVOICE_HEADER.DUE_DATE", "Field", {"reason": "Invoice due date anchor"}),
        RelationshipSpec("rule:BR-102", "BusinessRule", "DEPENDS_ON", "fld:CUSTOMER_MASTER.RISK_TIER", "Field", {"reason": "VIP tier check"}),
        RelationshipSpec("rule:BR-102", "BusinessRule", "DEPENDS_ON", "fld:CUSTOMER_MASTER.EXEMPT_FLAG", "Field", {"reason": "Exemption override"}),
        RelationshipSpec("rule:BR-103", "BusinessRule", "DEPENDS_ON", "fld:FEE_SCHEDULE.MAX_FEE_CAP", "Field", {"reason": "Regulatory fee ceiling"}),
        RelationshipSpec("rule:BR-104", "BusinessRule", "DEPENDS_ON", "rule:BR-101", "BusinessRule", {"reason": "Penalty applies only after grace period"}),
        RelationshipSpec("rule:BR-104", "BusinessRule", "DEPENDS_ON", "fld:INVOICE_HEADER.LATE_FEE_AMT", "Field", {"reason": "Target billed penalty field"}),
        RelationshipSpec("rule:BR-201", "BusinessRule", "DEPENDS_ON", "fld:ACCOUNT_BALANCE.ACCT_STATUS", "Field", {"reason": "Blocks inactive accounts"}),
        RelationshipSpec("rule:BR-202", "BusinessRule", "DEPENDS_ON", "fld:LOAN_ACCOUNT.DELINQ_STAGE", "Field", {"reason": "Escalation target state"}),
        RelationshipSpec("rule:BR-203", "BusinessRule", "DEPENDS_ON", "rule:BR-202", "BusinessRule", {"reason": "Penalty APR requires escalated delinquency"}),
        RelationshipSpec("rule:BR-203", "BusinessRule", "DEPENDS_ON", "fld:LOAN_ACCOUNT.INTEREST_RATE", "Field", {"reason": "Target rate surcharge field"}),
        RelationshipSpec("rule:BR-301", "BusinessRule", "DEPENDS_ON", "fld:INVOICE_HEADER.LATE_FEE_AMT", "Field", {"reason": "Fees settled first"}),
        RelationshipSpec("rule:BR-301", "BusinessRule", "DEPENDS_ON", "fld:ACCOUNT_BALANCE.CURRENT_BAL", "Field", {"reason": "Remaining principal reduction"}),
    ]

    return nodes, relationships


def validate_dataset_integrity(
    nodes: list[NodeSpec], relationships: list[RelationshipSpec]
) -> None:
    """Ensure all node IDs and relationship references are unique and valid before writing."""
    node_map: dict[str, NodeSpec] = {}
    for node in nodes:
        if node.label not in NODE_LABELS:
            raise ValueError(f"Unsupported node label: {node.label}")
        if node.id in node_map:
            raise ValueError(f"Duplicate node ID in seed dataset: {node.id}")
        node_map[node.id] = node

    seen_rel_ids: set[str] = set()
    for rel in relationships:
        if rel.rel_type not in RELATIONSHIP_TYPES:
            raise ValueError(f"Unsupported relationship type: {rel.rel_type}")
        src = node_map.get(rel.source_id)
        tgt = node_map.get(rel.target_id)
        if src is None or src.label != rel.source_label:
            raise ValueError(f"Invalid relationship source: {rel.source_id} ({rel.source_label})")
        if tgt is None or tgt.label != rel.target_label:
            raise ValueError(f"Invalid relationship target: {rel.target_id} ({rel.target_label})")
        if rel.stable_id in seen_rel_ids:
            raise ValueError(f"Duplicate relationship ID in seed dataset: {rel.stable_id}")
        seen_rel_ids.add(rel.stable_id)


def _ensure_uniqueness_constraints(driver: Driver, database: Optional[str]) -> int:
    """Create uniqueness constraints on stable `id` properties for all 7 node labels."""
    constraints_added = 0
    with driver.session(database=database, default_access_mode=WRITE_ACCESS) as session:
        for label in NODE_LABELS:
            escaped_label = _escape_cypher_identifier(label)
            constraint_name = f"{label.lower()}_id_unique"
            cypher = (
                f"CREATE CONSTRAINT `{constraint_name}` IF NOT EXISTS "
                f"FOR (n:{escaped_label}) REQUIRE n.id IS UNIQUE"
            )
            summary = session.run(cypher).consume()
            constraints_added += summary.counters.constraints_added
    return constraints_added


def _seed_graph_tx(
    tx: Any,
    nodes: list[NodeSpec],
    relationships: list[RelationshipSpec],
) -> dict[str, int]:
    """Execute all node and relationship MERGE operations inside one atomic write transaction."""
    stats = {
        "nodes_created": 0,
        "relationships_created": 0,
        "properties_set": 0,
    }

    nodes_by_label: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for node in nodes:
        nodes_by_label[node.label].append({"id": node.id, "props": node.properties})

    for label, rows in nodes_by_label.items():
        escaped_label = _escape_cypher_identifier(label)
        cypher = (
            f"UNWIND $rows AS row "
            f"MERGE (n:{escaped_label} {{id: row.id}}) "
            f"SET n += row.props"
        )
        summary = tx.run(cypher, {"rows": rows}).consume()
        stats["nodes_created"] += summary.counters.nodes_created
        stats["properties_set"] += summary.counters.properties_set

    rels_by_pattern: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for rel in relationships:
        rels_by_pattern[(rel.source_label, rel.rel_type, rel.target_label)].append(
            {
                "id": rel.stable_id,
                "source_id": rel.source_id,
                "target_id": rel.target_id,
                "props": rel.properties,
            }
        )

    for (src_lbl, rel_type, tgt_lbl), rows in rels_by_pattern.items():
        src_esc = _escape_cypher_identifier(src_lbl)
        rel_esc = _escape_cypher_identifier(rel_type)
        tgt_esc = _escape_cypher_identifier(tgt_lbl)
        cypher = (
            f"UNWIND $rows AS row "
            f"MATCH (a:{src_esc} {{id: row.source_id}}), (b:{tgt_esc} {{id: row.target_id}}) "
            f"MERGE (a)-[r:{rel_esc} {{id: row.id}}]->(b) "
            f"SET r += row.props "
            f"RETURN count(r) AS merged_count"
        )
        result = tx.run(cypher, {"rows": rows})
        record = result.single()
        summary = result.consume()
        merged_count = int(record["merged_count"]) if record else 0
        if merged_count != len(rows):
            raise RuntimeError(
                f"Expected {len(rows)} merged {rel_type} relationships for "
                f"{src_lbl}->{tgt_lbl}, got {merged_count}."
            )
        stats["relationships_created"] += summary.counters.relationships_created
        stats["properties_set"] += summary.counters.properties_set

    return stats


def _collect_live_counts(
    driver: Driver, database: Optional[str]
) -> tuple[dict[str, int], dict[str, int]]:
    """Verify node counts by label and relationship counts by type in a read transaction."""
    node_counts: dict[str, int] = {}
    rel_counts: dict[str, int] = {}

    with driver.session(database=database, default_access_mode=READ_ACCESS) as session:
        def _read_counts(tx: Any) -> tuple[dict[str, int], dict[str, int]]:
            n_counts: dict[str, int] = {}
            r_counts: dict[str, int] = {}
            for label in NODE_LABELS:
                esc = _escape_cypher_identifier(label)
                rec = tx.run(f"MATCH (n:{esc}) RETURN count(n) AS cnt").single()
                n_counts[label] = int(rec["cnt"]) if rec else 0
            for rel_type in RELATIONSHIP_TYPES:
                esc = _escape_cypher_identifier(rel_type)
                rec = tx.run(f"MATCH ()-[r:{esc}]->() RETURN count(r) AS cnt").single()
                r_counts[rel_type] = int(rec["cnt"]) if rec else 0
            return n_counts, r_counts

        node_counts, rel_counts = session.execute_read(_read_counts)

    return node_counts, rel_counts


def seed_enterprise_graph(
    settings: Optional[Settings] = None,
    driver_factory: Callable[..., Driver] = GraphDatabase.driver,
) -> SeedReport:
    """Seed the enterprise banking graph idempotently using primary Neo4j credentials."""
    resolved_settings = settings or Settings()
    if not resolved_settings.has_primary_credentials():
        raise RuntimeError(
            "Primary Neo4j write credentials (NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD) "
            "must be configured in .env to run the seeder."
        )

    nodes, relationships = build_enterprise_dataset()
    validate_dataset_integrity(nodes, relationships)

    started = time.perf_counter()
    driver = driver_factory(
        resolved_settings.neo4j_uri,
        auth=(
            resolved_settings.neo4j_username.strip(),
            resolved_settings.neo4j_password.get_secret_value(),
        ),
        connection_timeout=resolved_settings.query_timeout_seconds,
    )

    try:
        driver.verify_connectivity()
        database = resolved_settings.neo4j_database

        constraints_added = _ensure_uniqueness_constraints(driver, database)

        with driver.session(database=database, default_access_mode=WRITE_ACCESS) as session:
            tx_stats = session.execute_write(_seed_graph_tx, nodes, relationships)

        node_counts, rel_counts = _collect_live_counts(driver, database)
    except Neo4jError as exc:
        raise RuntimeError(
            f"Neo4j error during enterprise seeding ({exc.code or type(exc).__name__}): {exc.message}"
        ) from exc
    finally:
        driver.close()

    nodes_created = tx_stats["nodes_created"]
    rels_created = tx_stats["relationships_created"]
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

    return SeedReport(
        database=resolved_settings.neo4j_database,
        constraints_ensured=len(NODE_LABELS),
        constraints_added=constraints_added,
        nodes_total_spec=len(nodes),
        nodes_created=nodes_created,
        nodes_matched=len(nodes) - nodes_created,
        relationships_total_spec=len(relationships),
        relationships_created=rels_created,
        relationships_matched=len(relationships) - rels_created,
        properties_set=tx_stats["properties_set"],
        node_counts_by_label=node_counts,
        relationship_counts_by_type=rel_counts,
        elapsed_ms=elapsed_ms,
    )


def main() -> int:
    """CLI entrypoint for seeding the Neo4j enterprise sample graph."""
    try:
        report = seed_enterprise_graph()
    except Exception as exc:
        print(f"Seeder failed: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(report.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
