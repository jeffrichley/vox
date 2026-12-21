// Installed by `vox install opencode`: registers each OpenCode session with vox.
// vox pushes messages back through OpenCode's local HTTP API (see vox.adapters.opencode).
export const VoxPlugin = async ({ $, directory, serverUrl }) => {
  const env = [];
  if (serverUrl) env.push("--env", `OPENCODE_SERVER_URL=${serverUrl}`);
  if (process.env.OPENCODE_SERVER_PASSWORD) {
    env.push("--env", `OPENCODE_SERVER_PASSWORD=${process.env.OPENCODE_SERVER_PASSWORD}`);
  }
  const ids = new Map();
  const vox = async (...args) => {
    try {
      return (await $`vox ${args}`.quiet().text()).trim();
    } catch {
      return null; // vox not running: the session works as before
    }
  };
  return {
    event: async ({ event }) => {
      const session = event.properties?.info?.id ?? event.properties?.sessionID;
      if (!session) return;
      if (event.type === "session.created") {
        const id = await vox("agent", "register", "--harness", "opencode",
          "--session", session, "--folder", directory, ...env);
        if (id) ids.set(session, id.split(" ")[0]);
      } else if (event.type === "session.deleted" && ids.has(session)) {
        await vox("agent", "unregister", ids.get(session));
        ids.delete(session);
      }
    },
  };
};
