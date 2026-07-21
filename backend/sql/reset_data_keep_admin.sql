BEGIN;

-- Limpa dados operacionais e reseta IDs.
TRUNCATE TABLE
  alertas_admin,
  movimentos_itens,
  solicitacoes_itens,
  solicitacoes,
  movimentos,
  ferramentas
RESTART IDENTITY CASCADE;

-- Mantem somente o admin.
DELETE FROM usuarios
WHERE username <> 'admin';

-- Garante que o admin exista e esteja ativo.
INSERT INTO usuarios (username, senha_hash, role, ativo, criado_em)
SELECT
  'admin',
  '03ac674216f3e15c761ee1a5e255f067953623c8b388b4459e13f978d7c846f4', -- senha: 1234
  'ADMIN',
  1,
  NOW()::text
WHERE NOT EXISTS (
  SELECT 1
  FROM usuarios
  WHERE username = 'admin'
);

UPDATE usuarios
SET senha_hash = '03ac674216f3e15c761ee1a5e255f067953623c8b388b4459e13f978d7c846f4', -- senha: 1234
    role = 'ADMIN',
    ativo = 1
WHERE username = 'admin';

-- Config padrao.
INSERT INTO configuracoes_app (chave, valor)
VALUES ('supervisor_pode_ver_historico', '0')
ON CONFLICT (chave) DO UPDATE
SET valor = EXCLUDED.valor;

COMMIT;
