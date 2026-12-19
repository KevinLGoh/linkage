// Reads the compressed data `pack()` in linkgraph/store/view_pack.py writes. The page opens without a server, so every part is
// already in it; what is saved is the time and memory of decoding parts the view never shows.
import { unzlibSync } from "fflate";
import type { Claim, ClaimBlock, Community, Company, Ownership, Payload, PayloadEdge, PayloadNode, Snapshot, Unnamed } from "./types";

interface Packed { core: string; chunks: Record<string, string> }
type Core = Omit<Payload, "snapshots" | "claims" | "unnamed" | "owns"> & { cutoffs: string[] };
type SnapshotBody = Omit<Snapshot, "cutoff">;

/** Each chunk decoded is recorded as a performance measure of this name, so a browser or a test can see what was read. */
export const decodeMeasure = (name: string) => `decode ${name}`;

function decode<T>(name: string, text: string): T {
  const start = performance.now();
  const binary = atob(text), bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  const value = JSON.parse(new TextDecoder().decode(unzlibSync(bytes))) as T;
  performance.measure(decodeMeasure(name), { start, end: performance.now() });
  return value;
}

const once = <T>(read: () => T) => {
  let held: { value: T } | null = null;
  return () => (held ??= { value: read() }).value;
};

/** The page's data, with each snapshot, block of claims, the unnamed counterparties and ownership decoded when first read. */
export function readPacked(text: string): Payload {
  const { core, chunks } = JSON.parse(text) as Packed;
  const chunk = <T>(name: string) => once(() => {
    const value = decode<T>(name, chunks[name]);
    // Each chunk is decoded once, so its text is not kept beside what it decoded to.
    delete chunks[name];
    return value;
  });
  const { cutoffs, ...rest } = decode<Core>("core", core);
  const snapshots = cutoffs.map((cutoff, i): Snapshot => {
    const body = chunk<SnapshotBody>(`snapshot-${i}`);
    return {
      cutoff,
      get communities_by(): string { return body().communities_by; },
      get communities(): Community[] { return body().communities; },
      get nodes(): PayloadNode[] { return body().nodes; },
      get edges(): PayloadEdge[] { return body().edges; },
    };
  });
  const unnamed = chunk<Unnamed[]>("unnamed"), owned = "owns" in chunks ? ownership(cutoffs.length, chunk) : undefined;
  const find = claimFinder("claims", () => rest.claim_blocks, chunk), findOwned = owned && claimFinder("owns-claims", () => owned.claim_blocks, chunk);
  return {
    ...rest, snapshots, owns: owned,
    claims: new Proxy<Record<string, Claim>>({}, {
      get: (_, id) => typeof id === "string" ? find(id) ?? findOwned?.(id) : undefined,
    }),
    get unnamed() { return unnamed(); },
  };
}

type Chunk = <T>(name: string) => () => T;

/** Finds a claim by id, decoding only the block that holds it. */
function claimFinder(prefix: string, read: () => ClaimBlock[], chunk: Chunk) {
  const blocks = once(() => new Map(read().flatMap((block, i) => {
    const claims = chunk<Record<string, Claim>>(`${prefix}-${i}`);
    return Object.values(block).flat().map((id): [string, typeof claims] => [String(id), claims]);
  })));
  return (id: string): Claim | undefined => blocks().get(id)?.()[id];
}

function ownership(cutoffs: number, chunk: Chunk): Ownership {
  const core = chunk<{ companies: Company[]; claim_blocks: ClaimBlock[] }>("owns");
  const snapshots = Array.from({ length: cutoffs }, (_, i) => chunk<Pick<Snapshot, "nodes" | "edges">>(`owns-snapshot-${i}`));
  return {
    get companies() { return core().companies; },
    get claim_blocks() { return core().claim_blocks; },
    snapshot: (index) => snapshots[index](),
  };
}
