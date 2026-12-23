-- Run as database administrator after migrations. Synthetic fixtures roll back.
BEGIN;
DO $$
DECLARE
  owner UUID := gen_random_uuid(); peer UUID := gen_random_uuid(); store UUID := gen_random_uuid();
  obj UUID := gen_random_uuid(); rec UUID := gen_random_uuid(); role_name TEXT;
BEGIN
  INSERT INTO auth.users(id,email,raw_user_meta_data,created_at) VALUES
    (owner,owner::text || '@example.invalid','{"role":"patient"}',now()),
    (peer,peer::text || '@example.invalid','{"role":"provider"}',now());
  INSERT INTO public.record_views(id,owner_id,recipient_id,recipient_name,state,expires_at)
    VALUES(rec,owner,peer,'Synthetic clinic','active',now() + interval '1 day');
  BEGIN
    UPDATE public.record_views SET state='ended' WHERE id=rec;
    RAISE EXCEPTION 'View ended without a time or deletion';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  UPDATE public.record_views SET state='ending', ended_at=now(), ended_reason='revoked' WHERE id=rec;
  UPDATE public.record_views SET state='ended', deleted_at=now() WHERE id=rec;
  FOREACH role_name IN ARRAY ARRAY['anon','authenticated'] LOOP
    ASSERT NOT has_table_privilege(role_name,'public.record_views','SELECT,INSERT,UPDATE,DELETE'), role_name || ' can reach views';
  END LOOP;

  -- The API deletes a view in this order: wrapped keys, record, stored object.
  INSERT INTO public.patient_storage(id,owner_id,patient_hash,bucket_name,namespace,hash_key_version,encryption_key_version,wrapped_key)
    VALUES(store,owner,repeat('a',52),'ml-p-' || repeat('a',52),'test','v1','v1','synthetic-wrapped-key');
  INSERT INTO public.storage_objects(id,owner_id,patient_storage_id,object_key,mime_type,plaintext_size,ciphertext_size,ciphertext_sha256,encryption_format,client_info,status)
    VALUES(obj,owner,store,'documents/' || obj::text || '.enc','text/plain',2,30,repeat('a',64),'client-x25519-v1',
           jsonb_build_object('manifest',jsonb_build_object('record_id',rec)),'uploaded');
  PERFORM public.publish_hippius_document(owner,rec,obj,'record-view.txt','','Record view');
  INSERT INTO public.document_key_envelopes(object_id,owner_id,recipient_id,envelope) VALUES(obj,owner,peer,'{}');
  ASSERT (SELECT id FROM public.storage_objects WHERE client_info->'manifest'->>'record_id'=rec::text) = obj;
  DELETE FROM public.document_key_envelopes WHERE object_id=obj;
  DELETE FROM public.records WHERE id=rec AND storage_object_id=obj;
  DELETE FROM public.storage_objects WHERE id=obj;
  ASSERT EXISTS (SELECT 1 FROM public.record_views WHERE id=rec), 'View history was lost';
END;
$$;
ROLLBACK;
