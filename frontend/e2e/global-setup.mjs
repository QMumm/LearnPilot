import { startServers } from "./serve.mjs";

export default async function globalSetup() {
  return startServers();
}
