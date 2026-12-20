type Owned = { namespace: string; uid: string | null; controllerUid?: string | null; name: string }

export function deploymentPods<T extends Owned>(deployment: Owned, sets: Owned[], pods: T[]) {
  const owners = new Map<string, string>()
  for (const rs of sets) {
    if (deployment.uid && rs.uid && rs.namespace === deployment.namespace && rs.controllerUid === deployment.uid) {
      owners.set(rs.uid, rs.name)
    }
  }
  return pods.flatMap(pod => {
    const owner = pod.controllerUid && owners.get(pod.controllerUid)
    return owner && pod.namespace === deployment.namespace ? [{ pod, owner }] : []
  })
}
