"""DD-0: the decision questions under test, as DATA. Each is
(question_type, question text, [(option_key, option description)...]).
The same descriptions go to both backends (DD-SPEC HA-1), and the keys are
what labels in labels/*.jsonl use.

Topic-agnostic by construction (I-DD9): no option names a technology.
"""

INTENT = ("intent", "What is the learner doing in their latest message?", [
    ("concept", "asking what something means, why it matters, or how two things compare (nothing they ran has failed)"),
    ("diagnose", "reporting that something they tried or ran did not work, and wanting the cause or a fix"),
    ("check", "asking whether their own answer, understanding, or file is correct"),
    ("howto", "asking how to do a task or for an example to use (nothing has failed yet)"),
    ("other", "something else: a greeting, a request for a new feature, or chit-chat"),
])

HAS_OBSERVATION = ("has_observation", "Does the latest message include actual output that the learner observed from something they ran (an error message, command output, logs, or printed results)?", [
    ("yes", "yes: it includes observed output or error text, verbatim or nearly verbatim"),
    ("no", "no: it has only a question, commands, code, or configuration, or describes a problem without the actual output"),
])

SUFFICIENCY = ("sufficient", "Do the retrieved passages contain the information needed to answer the question?", [
    ("yes", "yes: the passages directly cover what is needed to answer"),
    ("no", "no: the passages are about something else or miss what is needed"),
])

ALL = {q[0]: q for q in (INTENT, HAS_OBSERVATION, SUFFICIENCY)}
