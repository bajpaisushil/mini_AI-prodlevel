import { send, toError, userHeaders } from "@/api/client";

/** Save what an address returns as a file. A plain link could not say who is asking. */
export async function download(address: string, name: string) {
  const response = await send(address, { headers: userHeaders() }).catch((error: Error) => error);
  if (response instanceof Error || !response.ok) {
    alert(`${name} could not be saved: ${(response instanceof Error ? response : await toError(response)).message}`);
    return;
  }
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await response.blob());
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}
