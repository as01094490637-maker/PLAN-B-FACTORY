-- Explicit local synthetic-fixture migration. Install as schema owner only.
-- Do not grant the generated worker, regular primary or web client this role.
CREATE TABLE public.recovery_sync_sessions (
    run_id UUID PRIMARY KEY,
    incident_id UUID NOT NULL,
    epoch BIGINT NOT NULL CHECK (epoch >= 0),
    frozen_hwm BIGINT NOT NULL CHECK (frozen_hwm >= 0),
    digest TEXT NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    events JSONB NOT NULL CHECK (jsonb_typeof(events) = 'array')
);
REVOKE ALL ON TABLE public.recovery_sync_sessions FROM PUBLIC;

CREATE FUNCTION public.register_recovery_sync(p_run UUID, p_incident UUID, p_epoch BIGINT, p_hwm BIGINT, p_digest TEXT, p_events JSONB)
RETURNS VOID LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE f public.service_write_fence%ROWTYPE; s public.recovery_sync_sessions%ROWTYPE;
BEGIN
    SELECT * INTO f FROM public.service_write_fence WHERE singleton=1 FOR UPDATE;
    IF NOT FOUND OR f.mode <> 'NONE' OR f.epoch <> p_epoch THEN RAISE EXCEPTION 'SYNC_FENCE_CLOSED'; END IF;
    IF jsonb_typeof(p_events) IS DISTINCT FROM 'array' OR jsonb_array_length(p_events)>1000 THEN
        RAISE EXCEPTION 'INVALID_FROZEN_EVENTS';
    END IF;
    IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_events) e WHERE (e->>'source_local_seq')::BIGINT>p_hwm
       OR (e->'stored_order'->>'incident_id')::UUID IS DISTINCT FROM p_incident
       OR e->'stored_order'->>'source' IS DISTINCT FROM 'fallback') THEN RAISE EXCEPTION 'INVALID_FROZEN_SCOPE'; END IF;
    IF (SELECT count(DISTINCT e->>'event_id') FROM jsonb_array_elements(p_events) e) <> jsonb_array_length(p_events)
       OR (SELECT count(DISTINCT e->>'idempotency_key') FROM jsonb_array_elements(p_events) e) <> jsonb_array_length(p_events)
       OR (SELECT count(DISTINCT e->>'source_local_seq') FROM jsonb_array_elements(p_events) e) <> jsonb_array_length(p_events) THEN
        RAISE EXCEPTION 'DUPLICATE_FROZEN_EVENTS'; END IF;
    SELECT * INTO s FROM public.recovery_sync_sessions WHERE run_id=p_run;
    IF FOUND THEN
        IF (s.incident_id,s.epoch,s.frozen_hwm,s.digest,s.events) IS DISTINCT FROM (p_incident,p_epoch,p_hwm,p_digest,p_events) THEN
            RAISE EXCEPTION 'FROZEN_SESSION_CHANGED'; END IF;
        RETURN;
    END IF;
    INSERT INTO public.recovery_sync_sessions VALUES(p_run,p_incident,p_epoch,p_hwm,p_digest,p_events);
END; $$;

CREATE FUNCTION public.import_recovery_event(p_run UUID,p_incident UUID,p_epoch BIGINT,p_event JSONB)
RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE f public.service_write_fence%ROWTYPE; s public.recovery_sync_sessions%ROWTYPE;
    o public.orders%ROWTYPE; r public.sync_receipts%ROWTYPE; p JSONB;
    e_id UUID; k UUID; rd TEXT; od TEXT; rid UUID; created BOOLEAN:=FALSE;
BEGIN
    SELECT * INTO f FROM public.service_write_fence WHERE singleton=1 FOR UPDATE;
    IF NOT FOUND OR f.mode <> 'NONE' OR f.epoch <> p_epoch THEN RAISE EXCEPTION 'SYNC_FENCE_CLOSED'; END IF;
    SELECT * INTO s FROM public.recovery_sync_sessions WHERE run_id=p_run;
    IF NOT FOUND OR s.incident_id <> p_incident OR s.epoch <> p_epoch OR NOT EXISTS (
        SELECT 1 FROM jsonb_array_elements(s.events) e WHERE e=p_event) THEN RAISE EXCEPTION 'EVENT_OUTSIDE_SESSION'; END IF;
    p:=p_event->'stored_order'; e_id:=(p_event->>'event_id')::UUID; k:=(p_event->>'idempotency_key')::UUID;
    rd:=p_event->>'request_digest'; od:=p_event->>'order_digest';
    IF p->>'source' IS DISTINCT FROM 'fallback' OR (p->>'incident_id')::UUID IS DISTINCT FROM p_incident
       OR (p->>'idempotency_key')::UUID IS DISTINCT FROM k OR p->>'request_digest' IS DISTINCT FROM rd
       OR p->>'order_digest' IS DISTINCT FROM od OR p->>'order_ref' IS DISTINCT FROM p_event->>'fallback_order_ref'
       OR (p->>'source_local_seq')::BIGINT IS DISTINCT FROM (p_event->>'source_local_seq')::BIGINT THEN
        RAISE EXCEPTION 'EVENT_PAYLOAD_MISMATCH'; END IF;
    SELECT * INTO o FROM public.orders WHERE idempotency_key=k;
    IF FOUND THEN
        IF o.request_digest IS DISTINCT FROM rd OR o.order_digest IS DISTINCT FROM od
           OR o.payload_json->'normalized_request' IS DISTINCT FROM p->'normalized_request'
           OR o.payload_json->'priced_items' IS DISTINCT FROM p->'priced_items'
           OR o.payload_json->'total_amount_krw' IS DISTINCT FROM p->'total_amount_krw' THEN
            RAISE EXCEPTION 'ORDER_PAYLOAD_CONFLICT'; END IF;
    ELSE
        INSERT INTO public.orders(order_ref,idempotency_key,request_digest,order_digest,payload_json,total_amount_krw,source,incident_id,created_at,imported_at)
        VALUES((p->>'order_ref')::UUID,k,rd,od,p,(p->>'total_amount_krw')::BIGINT,'fallback',p_incident,(p->>'created_at')::TIMESTAMPTZ,CURRENT_TIMESTAMP)
        RETURNING * INTO o; created:=TRUE;
    END IF;
    SELECT * INTO r FROM public.sync_receipts WHERE source_event_id=e_id OR idempotency_key=k;
    IF FOUND THEN
        IF (r.source_event_id,r.idempotency_key,r.request_digest,r.order_digest,r.primary_order_id,r.run_id,r.incident_id)
           IS DISTINCT FROM (e_id,k,rd,od,o.id,p_run,p_incident) THEN RAISE EXCEPTION 'RECEIPT_CONFLICT'; END IF;
        rid:=r.receipt_id;
    ELSE
        rid:=gen_random_uuid();
        INSERT INTO public.sync_receipts(receipt_id,source_event_id,idempotency_key,primary_order_id,request_digest,order_digest,run_id,incident_id,received_at)
        VALUES(rid,e_id,k,o.id,rd,od,p_run,p_incident,CURRENT_TIMESTAMP);
    END IF;
    RETURN jsonb_build_object('event_id',e_id,'receipt_id',rid,'primary_order_ref',o.order_ref,'idempotency_key',k,
        'request_digest',rd,'order_digest',od,'outcome',CASE WHEN created THEN 'created' ELSE 'already_present' END);
END; $$;

CREATE FUNCTION public.read_recovery_receipts(p_run UUID,p_incident UUID,p_epoch BIGINT)
RETURNS TABLE(source_event_id UUID,idempotency_key UUID,request_digest TEXT,order_digest TEXT,payload_json JSONB,receipt_id UUID,primary_order_ref UUID)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE f public.service_write_fence%ROWTYPE;
BEGIN
    SELECT * INTO f FROM public.service_write_fence WHERE singleton=1 FOR UPDATE;
    IF NOT FOUND OR f.mode <> 'NONE' OR f.epoch <> p_epoch THEN RAISE EXCEPTION 'SYNC_FENCE_CLOSED'; END IF;
    IF NOT EXISTS (SELECT 1 FROM public.recovery_sync_sessions s WHERE s.run_id=p_run AND s.incident_id=p_incident AND s.epoch=p_epoch) THEN
        RAISE EXCEPTION 'SYNC_SESSION_MISSING'; END IF;
    RETURN QUERY SELECT r.source_event_id,r.idempotency_key,r.request_digest,r.order_digest,o.payload_json,r.receipt_id,o.order_ref
      FROM public.sync_receipts r JOIN public.orders o ON o.id=r.primary_order_id WHERE r.run_id=p_run AND r.incident_id=p_incident;
END; $$;
REVOKE ALL ON FUNCTION public.register_recovery_sync(UUID,UUID,BIGINT,BIGINT,TEXT,JSONB) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.import_recovery_event(UUID,UUID,BIGINT,JSONB) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.read_recovery_receipts(UUID,UUID,BIGINT) FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO recovery_sync;
GRANT EXECUTE ON FUNCTION public.register_recovery_sync(UUID,UUID,BIGINT,BIGINT,TEXT,JSONB) TO recovery_sync;
GRANT EXECUTE ON FUNCTION public.import_recovery_event(UUID,UUID,BIGINT,JSONB) TO recovery_sync;
GRANT EXECUTE ON FUNCTION public.read_recovery_receipts(UUID,UUID,BIGINT) TO recovery_sync;
