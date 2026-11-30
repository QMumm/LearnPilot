import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { useSubjects } from "../api/queries";
import type { Subject } from "../api/types";

interface SubjectContextValue {
  subjects: Subject[];
  subject: Subject | undefined;
  setSubjectId: (id: string) => void;
  isLoading: boolean;
  error: Error | null;
  refetch: () => void;
}

const STORAGE_KEY = "learnpilot.activeSubject";

const SubjectContext = createContext<SubjectContextValue | null>(null);

export function SubjectProvider({ children }: { children: ReactNode }) {
  const { data, isLoading, error, refetch } = useSubjects();
  const [subjectId, setSubjectIdState] = useState<string | undefined>(() => {
    try {
      return window.localStorage.getItem(STORAGE_KEY) ?? undefined;
    } catch {
      return undefined;
    }
  });

  const subjects = data ?? [];

  const subject = useMemo(() => {
    if (subjects.length === 0) return undefined;
    return subjects.find((item) => item.id === subjectId) ?? subjects[0];
  }, [subjects, subjectId]);

  useEffect(() => {
    if (!subject) return;
    if (subject.id === subjectId) return;
    setSubjectIdState(subject.id);
    try {
      window.localStorage.setItem(STORAGE_KEY, subject.id);
    } catch {
      /* storage unavailable */
    }
  }, [subject, subjectId]);

  const setSubjectId = (id: string) => {
    setSubjectIdState(id);
    try {
      window.localStorage.setItem(STORAGE_KEY, id);
    } catch {
      /* storage unavailable */
    }
  };

  const value: SubjectContextValue = {
    subjects,
    subject,
    setSubjectId,
    isLoading,
    error: (error as Error) ?? null,
    refetch: () => void refetch(),
  };

  return <SubjectContext.Provider value={value}>{children}</SubjectContext.Provider>;
}

export function useActiveSubject(): SubjectContextValue {
  const context = useContext(SubjectContext);
  if (!context) throw new Error("useActiveSubject must be used inside SubjectProvider");
  return context;
}
