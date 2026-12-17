-- CareTrace v3 ledger. Synthetic data only. Not for clinical use.
-- Timestamps are timestamptz (UTC). The demo zone is applied when rendering.

CREATE TABLE IF NOT EXISTS cases (
    id uuid PRIMARY KEY,
    case_ref text NOT NULL,
    patient_id text NOT NULL,
    public_alias text NOT NULL,
    revision integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT cases_revision_nonnegative CHECK (revision >= 0),
    CONSTRAINT cases_case_ref_unique UNIQUE (case_ref),
    CONSTRAINT cases_public_alias_unique UNIQUE (public_alias)
);

CREATE TABLE IF NOT EXISTS sources (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id),
    source_ref text NOT NULL,
    reported_subject text NOT NULL,
    received_at timestamptz NOT NULL,
    hash text NOT NULL,
    kind text NOT NULL,
    body_text text NOT NULL DEFAULT '',
    body_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    suppressed boolean NOT NULL DEFAULT false,
    CONSTRAINT sources_case_hash_unique UNIQUE (case_id, hash)
);

CREATE INDEX IF NOT EXISTS sources_case_ref_idx
    ON sources (case_id, source_ref, received_at);

CREATE TABLE IF NOT EXISTS fact_versions (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id),
    fact_key text NOT NULL,
    concept text NOT NULL,
    value_json jsonb NOT NULL,
    unit text,
    source_id uuid NOT NULL REFERENCES sources (id),
    effective_from timestamptz NOT NULL,
    effective_to timestamptz,
    known_from timestamptz NOT NULL,
    known_to timestamptz,
    state text NOT NULL,
    replaces_id uuid REFERENCES fact_versions (id),
    assertion_kind text NOT NULL,
    unresolved_ref text,
    unit_review boolean NOT NULL DEFAULT false,
    suppressed boolean NOT NULL DEFAULT false,
    CONSTRAINT fact_versions_state_check CHECK (
        state IN ('active', 'unresolved', 'superseded', 'invalidated')
    ),
    CONSTRAINT fact_versions_assertion_check CHECK (
        assertion_kind IN ('state', 'succession', 'claim', 'correction', 'citation')
    ),
    CONSTRAINT fact_versions_effective_order CHECK (
        effective_to IS NULL OR effective_from < effective_to
    ),
    CONSTRAINT fact_versions_known_order CHECK (
        known_to IS NULL OR known_from < known_to
    )
);

CREATE INDEX IF NOT EXISTS fact_versions_bitemporal_idx
    ON fact_versions (case_id, concept, effective_from, known_from);

CREATE INDEX IF NOT EXISTS fact_versions_ref_idx
    ON fact_versions (case_id, unresolved_ref);

CREATE TABLE IF NOT EXISTS decisions (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id),
    run_id uuid NOT NULL,
    agent text NOT NULL,
    input_manifest jsonb NOT NULL,
    model text NOT NULL,
    prompt_hash text NOT NULL,
    conversation_id text,
    trace_ref text,
    created_at timestamptz NOT NULL DEFAULT now(),
    attempt_key text NOT NULL,
    case_revision integer NOT NULL,
    CONSTRAINT decisions_attempt_unique UNIQUE (case_id, run_id, agent, attempt_key)
);

CREATE TABLE IF NOT EXISTS artifacts (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id),
    logical_id text NOT NULL,
    version integer NOT NULL,
    decision_id uuid NOT NULL REFERENCES decisions (id),
    content_hash text NOT NULL,
    predecessor_id uuid REFERENCES artifacts (id),
    action_state text NOT NULL,
    content_json jsonb NOT NULL,
    frozen boolean NOT NULL DEFAULT false,
    review_state text NOT NULL DEFAULT 'recorded',
    CONSTRAINT artifacts_version_positive CHECK (version >= 1),
    CONSTRAINT artifacts_logical_version_unique UNIQUE (case_id, logical_id, version),
    CONSTRAINT artifacts_action_state_check CHECK (
        action_state IN (
            'draft', 'approved', 'queued', 'delivered', 'completed', 'unaffected'
        )
    )
);

CREATE INDEX IF NOT EXISTS artifacts_case_logical_idx
    ON artifacts (case_id, logical_id, version);

CREATE TABLE IF NOT EXISTS edges (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id),
    parent_type text NOT NULL,
    parent_id uuid NOT NULL,
    child_type text NOT NULL,
    child_id uuid NOT NULL,
    relation text NOT NULL,
    run_id uuid NOT NULL,
    CONSTRAINT edges_parent_type_check CHECK (
        parent_type IN ('source', 'fact', 'decision', 'artifact')
    ),
    CONSTRAINT edges_child_type_check CHECK (
        child_type IN ('source', 'fact', 'decision', 'artifact')
    ),
    CONSTRAINT edges_relation_check CHECK (
        relation IN ('supplied', 'cited', 'produced', 'derived', 'retrieved')
    ),
    CONSTRAINT edges_unique_directed UNIQUE (
        case_id, parent_type, parent_id, child_type, child_id, relation, run_id
    )
);

CREATE INDEX IF NOT EXISTS edges_traversal_idx
    ON edges (case_id, run_id, parent_type, parent_id);

CREATE TABLE IF NOT EXISTS recalls (
    id uuid PRIMARY KEY,
    trigger_version uuid NOT NULL REFERENCES fact_versions (id),
    event_key text NOT NULL,
    case_id uuid NOT NULL REFERENCES cases (id),
    run_id uuid NOT NULL,
    state text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT recalls_event_key_unique UNIQUE (event_key)
);

CREATE TABLE IF NOT EXISTS recall_items (
    id uuid PRIMARY KEY,
    recall_id uuid NOT NULL REFERENCES recalls (id),
    artifact_id uuid NOT NULL REFERENCES artifacts (id),
    disposition text NOT NULL,
    owner text,
    CONSTRAINT recall_items_one_per_artifact UNIQUE (recall_id, artifact_id)
);

CREATE TABLE IF NOT EXISTS jobs (
    id uuid PRIMARY KEY,
    dedupe_key text NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    lease_until timestamptz,
    state text NOT NULL,
    recall_id uuid REFERENCES recalls (id),
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT jobs_attempts_nonnegative CHECK (attempts >= 0),
    CONSTRAINT jobs_dedupe_unique UNIQUE (dedupe_key)
);

CREATE INDEX IF NOT EXISTS jobs_lease_idx ON jobs (state, created_at);

CREATE TABLE IF NOT EXISTS audit_events (
    id uuid PRIMARY KEY,
    actor text NOT NULL,
    action text NOT NULL,
    refs jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    outcome text NOT NULL
);

CREATE TABLE IF NOT EXISTS rules (
    id uuid PRIMARY KEY,
    rule_key text NOT NULL,
    template text NOT NULL,
    condition jsonb NOT NULL,
    action text NOT NULL,
    version integer NOT NULL,
    approval jsonb,
    status text NOT NULL,
    scope text NOT NULL DEFAULT 'intake',
    meko_ref text,
    CONSTRAINT rules_version_positive CHECK (version >= 1),
    CONSTRAINT rules_key_version_unique UNIQUE (rule_key, version)
);

CREATE TABLE IF NOT EXISTS rule_incidents (
    id uuid PRIMARY KEY,
    rule_key text NOT NULL,
    case_id uuid NOT NULL REFERENCES cases (id),
    confirmed_at timestamptz,
    template text NOT NULL,
    missing_field text NOT NULL,
    triggering_status text NOT NULL,
    CONSTRAINT rule_incidents_case_candidate_unique UNIQUE (rule_key, case_id)
);

CREATE OR REPLACE FUNCTION caretrace_audit_append_only()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$;

DROP TRIGGER IF EXISTS audit_events_append_only ON audit_events;
CREATE TRIGGER audit_events_append_only
    BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW
    EXECUTE FUNCTION caretrace_audit_append_only();

CREATE OR REPLACE FUNCTION caretrace_fact_close_only()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.known_to IS NOT NULL THEN
        RAISE EXCEPTION 'fact version is closed';
    END IF;
    IF NEW.known_to IS NULL OR NEW.known_to <= OLD.known_from THEN
        RAISE EXCEPTION 'invalid knowledge close';
    END IF;
    IF NEW.case_id IS DISTINCT FROM OLD.case_id
        OR NEW.fact_key IS DISTINCT FROM OLD.fact_key
        OR NEW.concept IS DISTINCT FROM OLD.concept
        OR NEW.value_json IS DISTINCT FROM OLD.value_json
        OR NEW.unit IS DISTINCT FROM OLD.unit
        OR NEW.source_id IS DISTINCT FROM OLD.source_id
        OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
        OR NEW.effective_to IS DISTINCT FROM OLD.effective_to
        OR NEW.known_from IS DISTINCT FROM OLD.known_from
        OR NEW.state IS DISTINCT FROM OLD.state
        OR NEW.replaces_id IS DISTINCT FROM OLD.replaces_id
        OR NEW.assertion_kind IS DISTINCT FROM OLD.assertion_kind
        OR NEW.unresolved_ref IS DISTINCT FROM OLD.unresolved_ref
        OR NEW.unit_review IS DISTINCT FROM OLD.unit_review
        OR NEW.suppressed IS DISTINCT FROM OLD.suppressed
        OR NEW.id IS DISTINCT FROM OLD.id
    THEN
        RAISE EXCEPTION 'only known_to may change on a fact version';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS fact_versions_close_only ON fact_versions;
CREATE TRIGGER fact_versions_close_only
    BEFORE UPDATE ON fact_versions
    FOR EACH ROW
    EXECUTE FUNCTION caretrace_fact_close_only();

CREATE OR REPLACE FUNCTION caretrace_artifact_immutable()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.frozen AND NEW.frozen IS DISTINCT FROM TRUE THEN
        RAISE EXCEPTION 'artifact cannot be unfrozen';
    END IF;
    IF NEW.content_hash IS DISTINCT FROM OLD.content_hash
        OR NEW.content_json IS DISTINCT FROM OLD.content_json
        OR NEW.logical_id IS DISTINCT FROM OLD.logical_id
        OR NEW.version IS DISTINCT FROM OLD.version
        OR NEW.case_id IS DISTINCT FROM OLD.case_id
        OR NEW.decision_id IS DISTINCT FROM OLD.decision_id
        OR NEW.predecessor_id IS DISTINCT FROM OLD.predecessor_id
        OR NEW.action_state IS DISTINCT FROM OLD.action_state
        OR NEW.id IS DISTINCT FROM OLD.id
    THEN
        RAISE EXCEPTION 'artifact content is immutable';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS artifacts_immutable ON artifacts;
CREATE TRIGGER artifacts_immutable
    BEFORE UPDATE ON artifacts
    FOR EACH ROW
    EXECUTE FUNCTION caretrace_artifact_immutable();

CREATE OR REPLACE FUNCTION caretrace_node_case(node_type text, node_id uuid)
RETURNS uuid
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    found uuid;
BEGIN
    IF node_type = 'source' THEN
        SELECT case_id INTO found FROM sources WHERE id = node_id;
    ELSIF node_type = 'fact' THEN
        SELECT case_id INTO found FROM fact_versions WHERE id = node_id;
    ELSIF node_type = 'decision' THEN
        SELECT case_id INTO found FROM decisions WHERE id = node_id;
    ELSIF node_type = 'artifact' THEN
        SELECT case_id INTO found FROM artifacts WHERE id = node_id;
    ELSE
        RAISE EXCEPTION 'unknown node type %', node_type;
    END IF;
    RETURN found;
END;
$$;

CREATE OR REPLACE FUNCTION caretrace_edge_same_case()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    parent_case uuid;
    child_case uuid;
BEGIN
    parent_case := caretrace_node_case(NEW.parent_type, NEW.parent_id);
    child_case := caretrace_node_case(NEW.child_type, NEW.child_id);
    IF parent_case IS DISTINCT FROM NEW.case_id OR child_case IS DISTINCT FROM NEW.case_id THEN
        RAISE EXCEPTION 'edge endpoints must belong to the edge case';
    END IF;
    IF parent_case IS NULL OR child_case IS NULL THEN
        RAISE EXCEPTION 'edge endpoint is missing';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS edges_same_case ON edges;
CREATE TRIGGER edges_same_case
    BEFORE INSERT OR UPDATE ON edges
    FOR EACH ROW
    EXECUTE FUNCTION caretrace_edge_same_case();
