-- Groups all changes from the same import into one review when their base is unchanged.
ALTER TABLE import_batches ADD COLUMN change_set_id TEXT REFERENCES change_sets;
