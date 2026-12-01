-- 0.9: packs with regions (Canada's provinces) and a custom "another country" pack.

ALTER TABLE organisation ADD COLUMN region TEXT;        -- e.g. 'BC' for a Canadian pack
ALTER TABLE organisation ADD COLUMN tax_name TEXT;      -- the tax's own name, for the custom pack
ALTER TABLE organisation ADD COLUMN country_name TEXT;  -- the real country, for the custom pack
