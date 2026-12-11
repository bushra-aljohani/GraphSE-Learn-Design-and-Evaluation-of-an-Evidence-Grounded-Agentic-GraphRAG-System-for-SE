const ACTIVITY_LABELS = {
  tutor_agent: "Initial Tutor",
  tutor_agent_followup: "Initial Tutor follow-up",
  tutor_followup: "Tutor follow-up",
  v6_conversation_call: "Adaptive Dialogue Tutor",
  test_bank_mcq: "Practice MCQ Author",
  assessment_agent_question: "Assessment Question Generator",
  question: "Assessment Question Generator",
};

export function activityStepLabel(step) {
  if (!step) return "Unknown workflow step";
  if (ACTIVITY_LABELS[step]) return ACTIVITY_LABELS[step];
  return step
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}
