// ---- Shared by all generated clients (no packages needed) ----

/** A Solana address as Base58 text. The same type as in `@solana/kit`. */
export type Address = string & {
    readonly "__brand:@solana/kit": "Address";
    readonly "__encoding:@solana/kit": "base58";
};

/** An address as text, or anything that has one, such as a signer. */
export type AddressLike = string | { readonly address: string };

/** 0: read-only, 1: writable, 2: read-only signer, 3: writable signer. */
export type AccountRole = 0 | 1 | 2 | 3;

export interface AccountMeta {
    readonly address: Address;
    readonly role: AccountRole;
}

/** An instruction, as `@solana/kit` expects it. */
export interface Instruction {
    readonly programAddress: Address;
    readonly accounts: readonly AccountMeta[];
    readonly data: Uint8Array;
}

/** What can be passed for a value: large integers also as `number`. */
export type Input<T> = T extends bigint ? bigint | number
    : T extends Address ? AddressLike
    : T extends string | number | boolean | null | Uint8Array ? T
    : T extends Map<infer K, infer V> ? ReadonlyMap<Input<K>, Input<V>>
    : T extends Set<infer I> ? ReadonlySet<Input<I>>
    : T extends readonly (infer I)[] ? readonly Input<I>[]
    : { readonly [K in keyof T]: Input<T[K]> };

/** Encodes and decodes values (Borsh). */
export interface Codec<T> {
    write(out: number[], value: Input<T>): void;
    read(source: Source): T;
}

class Source {
    readonly data: Uint8Array;
    offset: number;

    constructor(data: Uint8Array, offset: number) {
        this.data = data;
        this.offset = offset;
    }

    take(size: number): Uint8Array {
        if (this.offset + size > this.data.length) throw new RangeError("the data ends too early for this type");
        this.offset += size;
        return this.data.slice(this.offset - size, this.offset);
    }
}

function writeInteger(out: number[], value: bigint | number, size: number, signed: boolean): void {
    const integer = BigInt(value); // throws for fractions
    const bits = BigInt(size * 8);
    const fitting = signed ? BigInt.asIntN(size * 8, integer) : BigInt.asUintN(size * 8, integer);
    if (fitting !== integer) throw new RangeError(`${value} does not fit in ${signed ? "i" : "u"}${bits}`);
    for (let i = 0n; i < bits; i += 8n) out.push(Number((integer >> i) & 255n));
}

function readInteger(source: Source, size: number, signed: boolean): bigint {
    const value = source.take(size).reduceRight((sum, byte) => (sum << 8n) | BigInt(byte), 0n);
    return signed ? BigInt.asIntN(size * 8, value) : value;
}

/** Up to 32 bits: a `number`. */
function small(size: number, signed: boolean): Codec<number> {
    return {
        write: (out, value) => writeInteger(out, value, size, signed),
        read: (source) => Number(readInteger(source, size, signed)),
    };
}

/** 64 and 128 bits: a `bigint`. */
function large(size: number, signed: boolean): Codec<bigint> {
    return {
        write: (out, value) => writeInteger(out, value, size, signed),
        read: (source) => readInteger(source, size, signed),
    };
}

const u8 = small(1, false), u16 = small(2, false), u32 = small(4, false), u64 = large(8, false), u128 = large(16, false);
const i8 = small(1, true), i16 = small(2, true), i32 = small(4, true), i64 = large(8, true), i128 = large(16, true);

const bool: Codec<boolean> = {
    write: (out, value) => { out.push(value ? 1 : 0); },
    read: (source) => source.take(1)[0] !== 0,
};

const pubkey: Codec<Address> = {
    write: (out, value) => { out.push(...addressBytes(value)); },
    read: (source) => encodeBase58(source.take(32)) as Address,
};

const bytes: Codec<Uint8Array> = {
    write: (out, value) => { u32.write(out, value.length); out.push(...value); },
    read: (source) => source.take(u32.read(source)),
};

const text: Codec<string> = {
    write: (out, value) => bytes.write(out, new TextEncoder().encode(value)),
    read: (source) => new TextDecoder().decode(bytes.read(source)),
};

function fixedBytes(count: number): Codec<Uint8Array> {
    return {
        write: (out, value) => {
            if (value.length !== count) throw new RangeError(`expected ${count} bytes, not ${value.length}`);
            out.push(...value);
        },
        read: (source) => source.take(count),
    };
}

function optional<T>(item: Codec<T>): Codec<T | null> {
    return {
        write: (out, value) => {
            out.push(value === null ? 0 : 1);
            if (value !== null) item.write(out, value as Input<T>);
        },
        read: (source) => (source.take(1)[0] === 0 ? null : item.read(source)),
    };
}

/** A `dict`: its entries after their number. Keys that are bytes are compared
 * as objects by `Map`, so look for them in `[...map.keys()]`. */
function dictionary<K, V>(key: Codec<K>, value: Codec<V>): Codec<Map<K, V>> {
    return {
        write: (out, map) => {
            const entries = [...(map as ReadonlyMap<Input<K>, Input<V>>)];
            u32.write(out, entries.length);
            for (const [k, v] of entries) { key.write(out, k); value.write(out, v); }
        },
        read: (source) => new Map(Array.from({ length: u32.read(source) }, () => [key.read(source), value.read(source)])),
    };
}

/** A `set`: its items after their number. */
function collection<T>(item: Codec<T>): Codec<Set<T>> {
    return {
        write: (out, set) => {
            const items = [...(set as ReadonlySet<Input<T>>)];
            u32.write(out, items.length);
            for (const each of items) item.write(out, each);
        },
        read: (source) => new Set(Array.from({ length: u32.read(source) }, () => item.read(source))),
    };
}

/** Without `count`: any number of items, stored after their number. */
function list<T>(item: Codec<T>, count?: number): Codec<T[]> {
    return {
        write: (out, value) => {
            const items = value as readonly Input<T>[];
            if (count === undefined) u32.write(out, items.length);
            else if (items.length !== count) throw new RangeError(`expected ${count} items, not ${items.length}`);
            for (const each of items) item.write(out, each);
        },
        read: (source) => Array.from({ length: count ?? u32.read(source) }, () => item.read(source)),
    };
}

function choice<T extends number>(variants: Readonly<Record<string, T>>): Codec<T> {
    const known = (value: unknown): value is T => Object.values<unknown>(variants).includes(value);
    return {
        write: (out, value) => {
            if (!known(value)) throw new RangeError(`${String(value)} is not one of ${Object.keys(variants).join(", ")}`);
            out.push(value);
        },
        read: (source) => {
            const value = source.take(1)[0];
            if (!known(value)) throw new RangeError(`${value} is not one of ${Object.keys(variants).join(", ")}`);
            return value;
        },
    };
}

function structure<T>(fields: { readonly [K in keyof T]: Codec<T[K]> }): Codec<T> {
    const entries = Object.entries(fields) as [string, Codec<unknown>][];
    return {
        write: (out, value) => {
            const values = value as Record<string, unknown>;
            for (const [name, codec] of entries) codec.write(out, values[name] as Input<unknown>);
        },
        read: (source) => Object.fromEntries(entries.map(([name, codec]) => [name, codec.read(source)])) as T,
    };
}

function encode<T>(codec: Codec<T>, value: Input<T>): Uint8Array {
    const out: number[] = [];
    codec.write(out, value);
    return Uint8Array.from(out);
}

function startsWith(data: Uint8Array, start: readonly number[]): boolean {
    return data.length >= start.length && start.every((byte, i) => data[i] === byte);
}

function fromBase64(content: string): Uint8Array {
    return Uint8Array.from(atob(content), (character) => character.charCodeAt(0));
}

const BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";

function encodeBase58(data: Uint8Array): string {
    let value = data.reduce((sum, byte) => (sum << 8n) | BigInt(byte), 0n);
    let digits = "";
    for (; value > 0n; value /= 58n) digits = BASE58[Number(value % 58n)] + digits;
    const zeros = data.findIndex((byte) => byte !== 0);
    return "1".repeat(zeros === -1 ? data.length : zeros) + digits;
}

function addressText(value: AddressLike): Address {
    const address = typeof value === "string" ? value : value.address;
    addressBytes(address); // throws if it is not an address
    return address as Address;
}

/** The 32 bytes of an address. */
export function addressBytes(value: AddressLike): Uint8Array {
    const address = typeof value === "string" ? value : value.address;
    let sum = 0n;
    for (const character of address) {
        const digit = BASE58.indexOf(character);
        if (digit === -1) throw new RangeError(`not an address: ${address}`);
        sum = sum * 58n + BigInt(digit);
    }
    const data = new Uint8Array(32);
    for (let i = 31; i >= 0; i--, sum >>= 8n) data[i] = Number(sum & 255n);
    if (sum !== 0n || encodeBase58(data) !== address) throw new RangeError(`not an address: ${address}`);
    return data;
}

// The curve of Solana's keys, ed25519: -x² + y² = 1 + D·x²·y² modulo P.
const P = 2n ** 255n - 19n;

function power(base: bigint, exponent: bigint): bigint {
    let result = 1n;
    for (let b = base % P, e = exponent; e > 0n; e >>= 1n, b = (b * b) % P) if (e & 1n) result = (result * b) % P;
    return result;
}

const D = ((P - 121665n) * power(121666n, P - 2n)) % P;

/** True if a keypair can exist for this address; never for a PDA. */
function isOnCurve(data: Uint8Array): boolean {
    const y = data.reduceRight((sum, byte) => (sum << 8n) | BigInt(byte), 0n) & (2n ** 255n - 1n);
    const ySquared = (y * y) % P;
    const xSquared = ((ySquared + P - 1n) * power(D * ySquared + 1n, P - 2n)) % P;
    return xSquared === 0n || power(xSquared, (P - 1n) / 2n) === 1n;
}

/** The program-derived address (PDA) of `seeds`. */
export async function findAddress(program: AddressLike, seeds: readonly Uint8Array[]): Promise<Address> {
    const end = [...addressBytes(program), ...new TextEncoder().encode("ProgramDerivedAddress")];
    for (const seed of seeds) if (seed.length > 32) throw new RangeError("a seed has at most 32 bytes");
    const start = seeds.flatMap((seed) => [...seed]);
    for (let bump = 255; bump >= 0; bump--) {
        const hash = await crypto.subtle.digest("SHA-256", Uint8Array.from([...start, bump, ...end]));
        const address = new Uint8Array(hash);
        if (!isOnCurve(address)) return encodeBase58(address) as Address;
    }
    throw new Error("no address exists for these seeds");
}

/** An account type of the program: finds, reads and decodes its accounts. */
class AccountType<T, S> {
    readonly name: string;
    readonly discriminator: readonly number[];
    private readonly codec: Codec<T>;
    private readonly seeds: ((fields: S) => Uint8Array[]) | undefined;

    constructor(name: string, discriminator: readonly number[], codec: Codec<T>, seeds?: (fields: S) => Uint8Array[]) {
        this.name = name;
        this.discriminator = discriminator;
        this.codec = codec;
        this.seeds = seeds;
    }

    /** The address of the account with these seed fields. */
    async address(fields: S, program: AddressLike = programAddress): Promise<Address> {
        if (this.seeds === undefined) throw new Error(`${this.name} accounts have no seeds`);
        return findAddress(program, this.seeds(fields));
    }

    /** The fields in an account's data. */
    decode(data: Uint8Array): T {
        if (!startsWith(data, this.discriminator)) throw new Error(`the account is not a ${this.name}`);
        return this.codec.read(new Source(data, this.discriminator.length));
    }

    /** Reads the account from a cluster, e.g. `"https://api.devnet.solana.com"`; null if it does not exist. */
    async fetch(rpcUrl: string, address: AddressLike, program: AddressLike = programAddress): Promise<T | null> {
        const params = [addressText(address), { encoding: "base64", commitment: "confirmed" }];
        const response = await fetch(rpcUrl, {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "getAccountInfo", params }),
        });
        if (!response.ok) throw new Error(`the RPC server answered ${response.status}`);
        const answer = await response.json() as {
            error?: { message: string };
            result?: { value: { owner: string; data: [string, string] } | null };
        };
        if (answer.error !== undefined) throw new Error(answer.error.message);
        const account = answer.result?.value ?? null;
        if (account === null) return null;
        if (account.owner !== addressText(program)) throw new Error(`the account is not a ${this.name}`);
        return this.decode(fromBase64(account.data[0]));
    }
}

function accountMetas(accounts: readonly (AddressLike | AccountMeta)[], writable: boolean): AccountMeta[] {
    return accounts.map((account) => typeof account === "object" && "role" in account
        ? account : { address: addressText(account), role: writable ? 1 : 0 });
}

/** The data of the program's own events in transaction logs. Programs can
 * log anything, so the lines of other programs are skipped. */
function eventData(logs: readonly string[], program: AddressLike): Uint8Array[] {
    const running: string[] = [];
    const found: Uint8Array[] = [];
    for (const line of logs) {
        const step = /^Program (\w+) (invoke \[|success$|failed)/.exec(line);
        if (step !== null) {
            if (step[2] === "invoke [") running.push(step[1] ?? "");
            else running.pop();
        } else if (line.startsWith("Program data: ") && running.at(-1) === addressText(program)) {
            found.push(fromBase64(line.slice("Program data: ".length)));
        }
    }
    return found;
}
