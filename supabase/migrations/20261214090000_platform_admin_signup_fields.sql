-- Admin signup collects first name, last name and phone number.
-- full_name stays the display name (panel, audit logs) and is written as "first last".
-- The new columns are nullable: an invited admin has no phone yet.
ALTER TABLE public.platform_admins
    ADD COLUMN first_name varchar(100),
    ADD COLUMN last_name varchar(100),
    ADD COLUMN phone varchar(30);

COMMENT ON COLUMN public.platform_admins.first_name IS 'First name given at signup.';
COMMENT ON COLUMN public.platform_admins.last_name IS 'Last name given at signup.';
COMMENT ON COLUMN public.platform_admins.phone IS 'Mobile number, E.164. Contact only, not a login identifier.';
COMMENT ON COLUMN public.platform_admins.password_hash IS 'bcrypt hash (includes salt and cost) of HMAC-SHA256(PASSWORD_SECRET_KEY, password). NEVER the plain password. NULL = invited, password not set yet.';
