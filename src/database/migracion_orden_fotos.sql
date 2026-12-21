-- Ejecutar una sola vez en la base de datos de Valencars, después de realizar una copia de seguridad.
-- Conserva el orden actual de las fotos (las más antiguas primero).
ALTER TABLE fotos ADD COLUMN orden INT NOT NULL DEFAULT 0;
UPDATE fotos SET orden = id;
CREATE INDEX idx_fotos_coche_orden ON fotos (coche_id, orden, id);
