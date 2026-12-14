-- One live admin account per phone number, like the rule for email. Signup checks this
-- first; the index also stops two signups at the same moment from both getting through.
CREATE UNIQUE INDEX uq_platform_admins_phone_live ON public.platform_admins (phone) WHERE deleted_at IS NULL;
