-- Install as the trusted schema owner. App role gets EXECUTE, not direct DML.
CREATE FUNCTION public.submit_primary_order(expected_epoch BIGINT, proposed JSONB)
RETURNS TABLE (payload_json JSONB, replayed BOOLEAN)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    current_mode TEXT;
    current_epoch BIGINT;
    existing public.orders%ROWTYPE;
    proposed_key UUID;
BEGIN
    SELECT f.mode,f.epoch INTO current_mode,current_epoch
    FROM public.service_write_fence AS f WHERE f.singleton=1 FOR UPDATE;
    IF NOT FOUND OR expected_epoch IS NULL OR expected_epoch < 0
       OR current_mode <> 'PRIMARY' OR current_epoch <> expected_epoch THEN
        RAISE EXCEPTION 'PRIMARY_FENCED' USING ERRCODE='PBF01';
    END IF;
    IF jsonb_typeof(proposed) IS DISTINCT FROM 'object'
       OR proposed->>'source' IS DISTINCT FROM 'primary'
       OR proposed->'source_local_seq' IS DISTINCT FROM 'null'::jsonb
       OR proposed->'incident_id' IS DISTINCT FROM 'null'::jsonb THEN
        RAISE EXCEPTION 'INVALID_PRIMARY_PAYLOAD' USING ERRCODE='PBF03';
    END IF;
    proposed_key := (proposed->>'idempotency_key')::UUID;
    IF proposed_key IS NULL THEN
        RAISE EXCEPTION 'INVALID_PRIMARY_KEY' USING ERRCODE='PBF03';
    END IF;
    SELECT o.* INTO existing FROM public.orders AS o WHERE o.idempotency_key=proposed_key;
    IF FOUND THEN
        IF existing.request_digest IS DISTINCT FROM proposed->>'request_digest'
           OR existing.payload_json->'normalized_request' IS DISTINCT FROM proposed->'normalized_request' THEN
            RAISE EXCEPTION 'IDEMPOTENCY_CONFLICT' USING ERRCODE='PBF02';
        END IF;
        RETURN QUERY SELECT existing.payload_json,TRUE;
        RETURN;
    END IF;
    INSERT INTO public.orders(order_ref,idempotency_key,request_digest,order_digest,payload_json,
        total_amount_krw,source,incident_id,created_at,imported_at)
    VALUES((proposed->>'order_ref')::UUID,proposed_key,proposed->>'request_digest',
        proposed->>'order_digest',proposed,(proposed->>'total_amount_krw')::BIGINT,
        'primary',NULL,(proposed->>'created_at')::TIMESTAMPTZ,NULL);
    RETURN QUERY SELECT proposed,FALSE;
END;
$$;
REVOKE ALL ON FUNCTION public.submit_primary_order(BIGINT,JSONB) FROM PUBLIC;
