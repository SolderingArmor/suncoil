/*
 * Reference counter program in C, written by hand in the style a C back end
 * (like PythSol's) would generate. Same behaviour as ../rust_counter, specified
 * in ../SPEC.md and tested by ../tests/test_counter.py.
 *
 * Uses the legacy Solana C SDK headers (last shipped in Solana 2.3.x).
 */
#include <solana_sdk.h>

/* ---- Layout (Anchor-compatible) ----------------------------------------- */

static const uint8_t COUNTER_DISC[8] = {255, 176, 4, 245, 188, 253, 124, 25};
static const uint8_t IX_INITIALIZE[8] = {175, 175, 109, 31, 13, 152, 155, 237};
static const uint8_t IX_INCREMENT[8] = {11, 18, 104, 9, 104, 174, 59, 33};

#define OFF_AUTHORITY 8
#define OFF_COUNT 40
#define OFF_BUMP 48
#define COUNTER_SIZE 49
#define ACCOUNT_STORAGE_OVERHEAD 128

static const uint8_t SEED_COUNTER[] = {'c', 'o', 'u', 'n', 't', 'e', 'r'};
static const SolPubkey SYSTEM_PROGRAM_ID = {{0}};

/* ---- Errors (Anchor error codes; custom error n is returned as n) -------- */

#define E_INSTRUCTION_FALLBACK_NOT_FOUND 101
#define E_INSTRUCTION_DID_NOT_DESERIALIZE 102
#define E_CONSTRAINT_MUT 2000
#define E_CONSTRAINT_SIGNER 2002
#define E_CONSTRAINT_SEEDS 2006
#define E_ACCOUNT_DISCRIMINATOR_MISMATCH 3002
#define E_ACCOUNT_DID_NOT_DESERIALIZE 3003
#define E_NOT_ENOUGH_ACCOUNT_KEYS 3005
#define E_ACCOUNT_OWNED_BY_WRONG_PROGRAM 3007
#define E_INVALID_PROGRAM_ID 3008
#define E_ACCOUNT_NOT_SYSTEM_OWNED 3011
#define E_OVERFLOW 6000

#define REQUIRE(cond, err) \
  do {                     \
    if (!(cond)) return (err); \
  } while (0)

/* Not declared by the legacy headers; provided by the runtime. */
uint64_t sol_get_rent_sysvar(void *rent);

static bool bytes_eq(const uint8_t *a, const uint8_t *b, uint64_t n) {
  for (uint64_t i = 0; i < n; i++) {
    if (a[i] != b[i]) return false;
  }
  return true;
}

static uint64_t read_u64(const uint8_t *p) {
  uint64_t v = 0;
  for (int i = 7; i >= 0; i--) v = (v << 8) | p[i];
  return v;
}

static void write_u64(uint8_t *p, uint64_t v) {
  for (int i = 0; i < 8; i++) {
    p[i] = (uint8_t)(v & 0xff);
    v >>= 8;
  }
}

/* ---- initialize ---------------------------------------------------------- */

static uint64_t initialize(SolParameters *params, const uint8_t *args, uint64_t args_len) {
  REQUIRE(args_len == 0, E_INSTRUCTION_DID_NOT_DESERIALIZE);
  REQUIRE(params->ka_num >= 3, E_NOT_ENOUGH_ACCOUNT_KEYS);
  SolAccountInfo *authority = &params->ka[0];
  SolAccountInfo *counter = &params->ka[1];
  SolAccountInfo *system_program = &params->ka[2];

  REQUIRE(authority->is_signer, E_CONSTRAINT_SIGNER);
  REQUIRE(authority->is_writable, E_CONSTRAINT_MUT);
  REQUIRE(counter->is_writable, E_CONSTRAINT_MUT);
  REQUIRE(SolPubkey_same(counter->owner, &SYSTEM_PROGRAM_ID), E_ACCOUNT_NOT_SYSTEM_OWNED);

  const SolSignerSeed find_seeds[] = {
      {SEED_COUNTER, sizeof(SEED_COUNTER)},
      {authority->key->x, SIZE_PUBKEY},
  };
  SolPubkey expected;
  uint8_t bump;
  REQUIRE(sol_try_find_program_address(find_seeds, 2, params->program_id, &expected, &bump) == SUCCESS,
          E_CONSTRAINT_SEEDS);
  REQUIRE(SolPubkey_same(counter->key, &expected), E_CONSTRAINT_SEEDS);
  REQUIRE(SolPubkey_same(system_program->key, &SYSTEM_PROGRAM_ID), E_INVALID_PROGRAM_ID);

  /* Rent: the runtime now exposes a single lamports-per-byte rate in the
     first 8 bytes of the Rent sysvar (exemption threshold folded in).
     The syscall requires an 8-byte-aligned buffer: a uint8_t[24] here
     compiled fine and failed at runtime with "Unaligned pointer". */
  uint64_t rent[3] = {0, 0, 0};
  REQUIRE(sol_get_rent_sysvar(rent) == SUCCESS, ERROR_INVALID_ARGUMENT);
  uint64_t lamports = (ACCOUNT_STORAGE_OVERHEAD + COUNTER_SIZE) * rent[0];

  /* system_program::create_account(from, to, lamports, space, owner) */
  uint8_t ix_data[4 + 8 + 8 + 32];
  write_u64(ix_data, 0); /* u32 discriminator 0, then lamports overwrite bytes 4.. */
  write_u64(ix_data + 4, lamports);
  write_u64(ix_data + 12, COUNTER_SIZE);
  sol_memcpy(ix_data + 20, params->program_id->x, SIZE_PUBKEY);

  SolAccountMeta metas[] = {
      {authority->key, true, true},
      {counter->key, true, true},
  };
  SolInstruction ix = {(SolPubkey *)&SYSTEM_PROGRAM_ID, metas, 2, ix_data, sizeof(ix_data)};

  uint8_t bump_seed[1] = {bump};
  const SolSignerSeed signer_seed[] = {
      {SEED_COUNTER, sizeof(SEED_COUNTER)},
      {authority->key->x, SIZE_PUBKEY},
      {bump_seed, 1},
  };
  const SolSignerSeeds signers[] = {{signer_seed, 3}};
  uint64_t r = sol_invoke_signed(&ix, params->ka, params->ka_num, signers, 1);
  if (r != SUCCESS) return r;

  /* After the CPI the runtime has updated the account's length in the input
     buffer, but SolAccountInfo.data_len is a stale copy (0) made by
     sol_deserialize. Re-read it from the buffer (u64 just before the data). */
  uint64_t live_len = *(const uint64_t *)(counter->data - 8);
  REQUIRE(live_len == COUNTER_SIZE, E_ACCOUNT_DID_NOT_DESERIALIZE);
  uint8_t *d = counter->data;
  sol_memcpy(d, COUNTER_DISC, 8);
  sol_memcpy(d + OFF_AUTHORITY, authority->key->x, SIZE_PUBKEY);
  write_u64(d + OFF_COUNT, 0);
  d[OFF_BUMP] = bump;
  return SUCCESS;
}

/* ---- increment ----------------------------------------------------------- */

static uint64_t increment(SolParameters *params, const uint8_t *args, uint64_t args_len) {
  REQUIRE(args_len == 8, E_INSTRUCTION_DID_NOT_DESERIALIZE);
  uint64_t amount = read_u64(args);
  REQUIRE(params->ka_num >= 2, E_NOT_ENOUGH_ACCOUNT_KEYS);
  SolAccountInfo *authority = &params->ka[0];
  SolAccountInfo *counter = &params->ka[1];

  REQUIRE(authority->is_signer, E_CONSTRAINT_SIGNER);
  REQUIRE(counter->is_writable, E_CONSTRAINT_MUT);
  REQUIRE(SolPubkey_same(counter->owner, params->program_id), E_ACCOUNT_OWNED_BY_WRONG_PROGRAM);
  REQUIRE(counter->data_len == COUNTER_SIZE, E_ACCOUNT_DID_NOT_DESERIALIZE);
  uint8_t *d = counter->data;
  REQUIRE(bytes_eq(d, COUNTER_DISC, 8), E_ACCOUNT_DISCRIMINATOR_MISMATCH);

  uint8_t bump_seed[1] = {d[OFF_BUMP]};
  const SolSignerSeed seeds[] = {
      {SEED_COUNTER, sizeof(SEED_COUNTER)},
      {authority->key->x, SIZE_PUBKEY},
      {bump_seed, 1},
  };
  SolPubkey expected;
  REQUIRE(sol_create_program_address(seeds, 3, params->program_id, &expected) == SUCCESS,
          E_CONSTRAINT_SEEDS);
  REQUIRE(SolPubkey_same(counter->key, &expected), E_CONSTRAINT_SEEDS);

  uint64_t count = read_u64(d + OFF_COUNT);
  uint64_t sum;
  REQUIRE(!__builtin_add_overflow(count, amount, &sum), E_OVERFLOW);
  write_u64(d + OFF_COUNT, sum);
  return SUCCESS;
}

/* ---- Entrypoint / dispatch ---------------------------------------------- */

extern uint64_t entrypoint(const uint8_t *input) {
  SolAccountInfo ka[3];
  SolParameters params = {.ka = ka};
  if (!sol_deserialize(input, &params, SOL_ARRAY_SIZE(ka))) {
    return ERROR_INVALID_ARGUMENT;
  }
  REQUIRE(params.data_len >= 8, E_INSTRUCTION_FALLBACK_NOT_FOUND);
  const uint8_t *args = params.data + 8;
  uint64_t args_len = params.data_len - 8;
  if (bytes_eq(params.data, IX_INITIALIZE, 8)) return initialize(&params, args, args_len);
  if (bytes_eq(params.data, IX_INCREMENT, 8)) return increment(&params, args, args_len);
  return E_INSTRUCTION_FALLBACK_NOT_FOUND;
}
