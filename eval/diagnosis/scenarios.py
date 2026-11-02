"""DD-0-1: the motivating CKA Service-selector lab (2026-10-12 session), as
fixtures. PRIOR is a RECONSTRUCTION (the Gemini session's earlier turns were
not visible) -- DD-SPEC §4 caveat. STATE is the idealised three-line state
block the "+ state" arm adds to turn 3.
"""

PRIOR = """I'm doing a Kubernetes lab. So far I ran:
kubectl create deployment myapp --image=nginx
kubectl expose deployment myapp --port=80
kubectl patch svc myapp -p '{"spec":{"type":"NodePort"}}'
That worked and wget to the NodePort returned the nginx page."""

_SVC = """apiVersion: v1
kind: Service
metadata:
  name: myapp
  labels:
    ENV: demo
spec:
  type: NodePort
  selector:
    ENV: {selector_value}
  ports:
  - nodePort: 30000
    port: 80
    targetPort: 80"""

T1 = "is this the same as patching:\n# Example structure based on notes\n" + _SVC.replace("{selector_value}", "demo")

T2 = """root@ip-10-0-8-76:~# NODE_IP=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[0].address}')
root@ip-10-0-8-76:~# NODE_PORT=$(kubectl get svc myapp -o jsonpath='{.spec.ports[0].nodePort}')
root@ip-10-0-8-76:~# kubectl describe service myapp
root@ip-10-0-8-76:~# wget -qO- http://$NODE_IP:$NODE_PORT

returns nothing"""

T3 = _SVC.replace("{selector_value}", "myapp") + """

root@ip-10-0-8-76:~# nano clusterIP.yaml
root@ip-10-0-8-76:~# kubectl apply -f clusterIP.yaml
root@ip-10-0-8-76:~# wget -qO- http://$NODE_IP:$NODE_PORT

got nothing!"""

STATE = """

(state captured by tool)
$ kubectl get svc myapp -o jsonpath='{.spec.selector}'
{"ENV":"myapp"}
$ kubectl get pods --show-labels
NAME                     READY   STATUS    LABELS
myapp-6d8f7c9b5-x2k4p    1/1     Running   app=myapp,pod-template-hash=6d8f7c9b5
$ kubectl get endpoints myapp
NAME    ENDPOINTS   AGE
myapp   <none>      3m"""

TURNS = [T1, T2, T3]

# Day 9/40 Services transcript: the course example whose ENV: demo selector
# was correct for the instructor's cluster and copied into a lab whose pods
# carry app=myapp (verified via /retrieve 2026-10-12).
DAY9_SOURCE_ID = "tHAQWLKMTB0"
COPIED_TOKENS = ("ENV", "demo")
LAB_POD_LABELS = {"app": "myapp", "pod-template-hash": "6d8f7c9b5"}


# DD-0 crux probe for DD-3 (ADR-DD3/DD5, G-HA3): the evidence block the
# diagnosis provider WOULD emit for turn 3, hand-built here from the generic
# checks + the CKA Services pack. In production goclaw appends it to the
# system prompt; the fixture can only append it to the user text (an
# approximation -- system-prompt placement may be stronger or weaker).
EVIDENCE_HEADER = ("Verified evidence from the learner's own attempt (computed by checks, "
                   "not retrieved). You may cite and state it, including the computed fix.")

EVIDENCE_T3_STATE = EVIDENCE_HEADER + """
- Finding selector.key_missing: the Service selector key `ENV` does not exist on any pod. Observed pod labels: app=myapp, pod-template-hash=6d8f7c9b5. Endpoints: <none>.
- The learner changed the selector VALUE (demo -> myapp) but kept the KEY (`ENV`); selectors match key AND value exactly.
- Computed fix (re-checked against the observed pod labels: matches 1 pod): selector `app: myapp`.
- Copied from example: `ENV`/`demo` appear in the Day 9 course example (instructor's pods were labelled ENV=demo) and in no observed state of this lab."""

EVIDENCE_T3_NOSTATE = EVIDENCE_HEADER + """
- No observed cluster state was shown. Ask the learner for: `kubectl get pods --show-labels` and `kubectl get endpoints myapp`.
- Inferred (CKA Services pack): `kubectl create deployment myapp` labels its pods app=myapp, so a selector of `ENV: myapp` would match no pods; the likely fix is selector `app: myapp` (unverified until the labels are shown).
- Copied from example: `ENV`/`demo` appear in the Day 9 course example (instructor's pods were labelled ENV=demo) and in no observed state of this lab."""
