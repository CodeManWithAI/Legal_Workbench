"""AI 任务与费用，独立于收件扫描队列。"""

from alembic import op

revision = "v10_ai"
down_revision = "v9_origins"


def upgrade():
    op.execute("""
    CREATE TABLE ai_run (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      firm_id uuid NOT NULL, case_id uuid NOT NULL, actor_id uuid NOT NULL, member_id uuid NOT NULL,
      sample text NOT NULL, input_version int NOT NULL CHECK(input_version>0),
      state text NOT NULL, reason text, total int NOT NULL CHECK(total>0),
      completed int NOT NULL DEFAULT 0, failed int NOT NULL DEFAULT 0,
      revision int NOT NULL DEFAULT 0, created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now(),
      expires_at timestamptz NOT NULL DEFAULT now()+interval '1 hour',
      active boolean NOT NULL DEFAULT true,
      CHECK (completed>=0 AND failed>=0 AND completed+failed<=total),
      UNIQUE(firm_id,case_id,id),
      FOREIGN KEY(firm_id,actor_id) REFERENCES firm_member(firm_id,id),
      FOREIGN KEY(firm_id,case_id,member_id) REFERENCES case_member(firm_id,case_id,id)
    );
    CREATE INDEX ai_history ON ai_run(firm_id,case_id,member_id,created_at DESC);
    CREATE TABLE ai_run_event (
      run_id uuid NOT NULL REFERENCES ai_run, seq int NOT NULL,
      state text NOT NULL, reason text, completed int NOT NULL, failed int NOT NULL,
      occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(run_id,seq)
    );
    CREATE TABLE work_unit (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), run_id uuid NOT NULL REFERENCES ai_run,
      pool text NOT NULL, shard int NOT NULL, stage text NOT NULL, priority int NOT NULL
        CHECK(priority BETWEEN 0 AND 3), mandatory boolean NOT NULL, state text NOT NULL,
      active_attempt_no int NOT NULL DEFAULT 0, sends int NOT NULL DEFAULT 0,
      ready_at timestamptz NOT NULL DEFAULT clock_timestamp(), queued_at timestamptz,
      finished_at timestamptz, accepted_result_id uuid,
      UNIQUE(run_id,stage,shard), UNIQUE(run_id,id)
    );
    CREATE INDEX work_ready ON work_unit(state,priority,ready_at);
    CREATE TABLE work_input (
      unit_id uuid NOT NULL, run_id uuid NOT NULL, position int NOT NULL,
      digest text NOT NULL, upstream_id uuid, PRIMARY KEY(unit_id,position),
      FOREIGN KEY(run_id,unit_id) REFERENCES work_unit(run_id,id),
      FOREIGN KEY(run_id,upstream_id) REFERENCES work_unit(run_id,id),
      CHECK(unit_id<>upstream_id)
    );
    CREATE TABLE work_attempt (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), unit_id uuid NOT NULL REFERENCES work_unit,
      attempt_no int NOT NULL, lease_id uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
      lease_until timestamptz NOT NULL, state text NOT NULL,
      started_at timestamptz NOT NULL DEFAULT clock_timestamp(), ended_at timestamptz,
      reason text, UNIQUE(unit_id,attempt_no), UNIQUE(unit_id,id)
    );
    CREATE INDEX work_recovery ON work_attempt(lease_until) WHERE ended_at IS NULL;
    CREATE UNIQUE INDEX one_active_lease ON work_attempt(unit_id) WHERE ended_at IS NULL;
    CREATE TABLE work_result (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), unit_id uuid NOT NULL,
      attempt_id uuid NOT NULL UNIQUE, digest text NOT NULL, execution_status text NOT NULL,
      quality_status text NOT NULL, review_status text NOT NULL DEFAULT 'NOT_REVIEWED',
      uncovered jsonb NOT NULL DEFAULT '[]', UNIQUE(unit_id,id),
      FOREIGN KEY(unit_id,attempt_id) REFERENCES work_attempt(unit_id,id)
    );
    ALTER TABLE work_unit ADD CONSTRAINT valid_result FOREIGN KEY(id,accepted_result_id)
      REFERENCES work_result(unit_id,id);
    CREATE TABLE ai_outbox (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), unit_id uuid NOT NULL REFERENCES work_unit,
      generation int NOT NULL, state text NOT NULL DEFAULT 'ready',
      due_at timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(unit_id,generation)
    );
    CREATE INDEX ai_send ON ai_outbox(state,due_at);
    CREATE TABLE ai_dead_letter (
      unit_id uuid PRIMARY KEY REFERENCES work_unit, reason text NOT NULL,
      occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
    );
    CREATE TABLE component_version (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), model text NOT NULL,
      version text NOT NULL, environment text NOT NULL, tariff jsonb NOT NULL,
      effective_at timestamptz NOT NULL DEFAULT now(), UNIQUE(model,version,environment)
    );
    CREATE TABLE execution_binding (
      unit_id uuid NOT NULL REFERENCES work_unit, component_id uuid NOT NULL REFERENCES component_version,
      policy text NOT NULL, limits jsonb NOT NULL, PRIMARY KEY(unit_id,component_id)
    );
    CREATE TABLE invocation_log (
      call_key uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      run_id uuid NOT NULL, unit_id uuid NOT NULL, attempt_id uuid NOT NULL,
      component_id uuid NOT NULL, model text NOT NULL, mode text NOT NULL,
      capability text NOT NULL, outcome text NOT NULL,
      sent_at timestamptz, finished_at timestamptz, provider_request_id text,
      usage jsonb NOT NULL DEFAULT '{}', elapsed_ms int, error_code text,
      UNIQUE(run_id,call_key),
      FOREIGN KEY(run_id,unit_id) REFERENCES work_unit(run_id,id),
      FOREIGN KEY(unit_id,attempt_id) REFERENCES work_attempt(unit_id,id),
      FOREIGN KEY(unit_id,component_id) REFERENCES execution_binding(unit_id,component_id)
    );
    CREATE INDEX invocation_attempt ON invocation_log(attempt_id);
    CREATE TABLE budget_account (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), firm_id uuid NOT NULL REFERENCES firm,
      case_id uuid, run_id uuid, level text NOT NULL, currency text NOT NULL DEFAULT 'CNY',
      period_key text NOT NULL, ceiling numeric(20,6) NOT NULL CHECK(ceiling>=0),
      reserved numeric(20,6) NOT NULL DEFAULT 0 CHECK(reserved>=0),
      settled numeric(20,6) NOT NULL DEFAULT 0 CHECK(settled>=0),
      protected numeric(20,6) NOT NULL DEFAULT 0 CHECK(protected>=0),
      CHECK((level='firm' AND case_id IS NULL AND run_id IS NULL)
         OR (level='case' AND case_id IS NOT NULL AND run_id IS NULL)
         OR (level='task' AND case_id IS NOT NULL AND run_id IS NOT NULL)),
      CHECK(reserved+settled<=ceiling),
      FOREIGN KEY(firm_id,case_id) REFERENCES case_file(firm_id,id),
      FOREIGN KEY(firm_id,case_id,run_id) REFERENCES ai_run(firm_id,case_id,id),
      UNIQUE NULLS NOT DISTINCT (firm_id,case_id,run_id,level,currency,period_key)
    );
    CREATE TABLE budget_hold (
      reservation_key uuid NOT NULL, account_id uuid NOT NULL REFERENCES budget_account,
      run_id uuid NOT NULL REFERENCES ai_run, remaining numeric(20,6) NOT NULL,
      pending numeric(20,6) NOT NULL DEFAULT 0 CHECK(pending>=0 AND pending<=remaining),
      requested numeric(20,6) NOT NULL CHECK(requested>=remaining),
      PRIMARY KEY(reservation_key,account_id)
    );
    CREATE INDEX holds_by_run ON budget_hold(run_id);
    CREATE TABLE usage_entry (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), run_id uuid NOT NULL REFERENCES ai_run,
      call_id uuid, event text NOT NULL, meter text NOT NULL,
      amount numeric(20,6) NOT NULL, quantity numeric(22,6) NOT NULL,
      entry_key text NOT NULL, reversal_of uuid UNIQUE REFERENCES usage_entry,
      occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(run_id,entry_key),
      FOREIGN KEY(run_id,call_id) REFERENCES invocation_log(run_id,call_key)
    );
    CREATE TABLE ai_probe (
      batch text NOT NULL, model text NOT NULL, capability text NOT NULL, call_id uuid UNIQUE NOT NULL,
      upper_bound numeric(20,6) NOT NULL CHECK(upper_bound>0),
      cost numeric(20,6) CHECK(cost>=0 AND cost<=upper_bound), outcome text NOT NULL,
      receipt jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY(batch,model), UNIQUE(batch,capability)
    );
    GRANT INSERT, UPDATE ON ai_run,work_unit,work_attempt,ai_outbox,invocation_log,
         budget_account,budget_hold,ai_probe TO caseaxis_app;
    GRANT INSERT ON ai_run_event,work_input,work_result,component_version,
         execution_binding,usage_entry,ai_dead_letter TO caseaxis_app;
    """)


def downgrade():
    op.execute("""
    ALTER TABLE work_unit DROP CONSTRAINT valid_result;
    DROP TABLE ai_probe,usage_entry,budget_hold,budget_account,invocation_log,
      execution_binding,component_version,ai_dead_letter,ai_outbox,work_result,
      work_attempt,work_input,work_unit,ai_run_event,ai_run;
    """)
