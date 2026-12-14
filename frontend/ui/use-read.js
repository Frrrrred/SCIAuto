import { n as react } from "./sciauto-jsx-runtime.js";
const Z = react();

export function useRead(request, action, args, revision = 0) {
  const key = JSON.stringify(args),
    [state, set] = Z.useState(null);
  Z.useEffect(() => {
    if (!args) return;
    const controller = new AbortController();
    request(action, JSON.parse(key), controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) set({ key, revision, data });
      })
      .catch((error) => {
        if (!controller.signal.aborted) set({ key, revision, isError: true, error: error.message });
      });
    return () => controller.abort();
  }, [key, request, action, revision]);
  return state?.key === key && state.revision === revision ? state : { isPending: !!args };
}
