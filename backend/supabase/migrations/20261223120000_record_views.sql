-- Temporary hospital views. Requires the client document encryption migration.
-- Rows stay after a view ends, so patients can see who had access. They hold no clinical data.
BEGIN;
CREATE TABLE public.record_views (
  id UUID PRIMARY KEY,
  owner_id UUID NOT NULL REFERENCES auth.users(id),
  recipient_id UUID NOT NULL REFERENCES auth.users(id),
  recipient_name TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('creating','active','ending','ended')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ NOT NULL,
  ended_at TIMESTAMPTZ,
  ended_reason TEXT CHECK (ended_reason IN ('revoked','expired','failed')),
  deleted_at TIMESTAMPTZ,
  CHECK (owner_id <> recipient_id),
  CHECK (expires_at > created_at),
  CHECK ((state IN ('creating','active')) = (ended_at IS NULL)),
  CHECK ((ended_at IS NULL) = (ended_reason IS NULL)),
  CHECK ((state = 'ended') = (deleted_at IS NOT NULL))
);
ALTER TABLE public.record_views ENABLE ROW LEVEL SECURITY;
-- Only the grant API reads or changes views, so a browser cannot extend an end date.
REVOKE ALL ON public.record_views FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.record_views TO service_role;
CREATE INDEX record_views_owner_idx ON public.record_views(owner_id);
CREATE INDEX record_views_recipient_idx ON public.record_views(recipient_id);
CREATE INDEX record_views_open_idx ON public.record_views(state) WHERE state <> 'ended';
-- Deleting a view finds its stored file by the signed manifest, even if publishing never finished.
CREATE INDEX storage_objects_client_record_idx
  ON public.storage_objects ((client_info->'manifest'->>'record_id')) WHERE client_info IS NOT NULL;
COMMENT ON TABLE public.record_views IS 'End dates and history of temporary record views. The encrypted file and wrapped keys are deleted when a view ends.';
NOTIFY pgrst, 'reload schema';
COMMIT;
