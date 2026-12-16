import { lazy } from "react";
import { Route, Routes } from "react-router-dom";

import { AppShell } from "./components/layout";
import { RouteContent } from "./components/route-content";
import { DashboardPage } from "./pages/Dashboard";

const CreateExamPage = lazy(() => import("./pages/CreateExam").then((page) => ({ default: page.CreateExamPage })));
const ExamOverviewPage = lazy(() => import("./pages/ExamOverview").then((page) => ({ default: page.ExamOverviewPage })));
const ExamPlayerPage = lazy(() => import("./pages/ExamPlayer").then((page) => ({ default: page.ExamPlayerPage })));
const ExamResultPage = lazy(() => import("./pages/ExamResult").then((page) => ({ default: page.ExamResultPage })));
const ExamsPage = lazy(() => import("./pages/Exams").then((page) => ({ default: page.ExamsPage })));
const MaterialDetailPage = lazy(() => import("./pages/MaterialDetail").then((page) => ({ default: page.MaterialDetailPage })));
const MaterialsPage = lazy(() => import("./pages/Materials").then((page) => ({ default: page.MaterialsPage })));
const ReviewsPage = lazy(() => import("./pages/Reviews").then((page) => ({ default: page.ReviewsPage })));
const ReviewSessionPage = lazy(() => import("./pages/Reviews").then((page) => ({ default: page.ReviewSessionPage })));
const NotFoundPage = lazy(() => import("./pages/Settings").then((page) => ({ default: page.NotFoundPage })));
const SettingsPage = lazy(() => import("./pages/Settings").then((page) => ({ default: page.SettingsPage })));
const TrainingPage = lazy(() => import("./pages/Training").then((page) => ({ default: page.TrainingPage })));
const TrainingSessionPage = lazy(() => import("./pages/TrainingSession").then((page) => ({ default: page.TrainingSessionPage })));
const WeaknessPage = lazy(() => import("./pages/Weakness").then((page) => ({ default: page.WeaknessPage })));
const WeeklyPage = lazy(() => import("./pages/Weekly").then((page) => ({ default: page.WeeklyPage })));

export default function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route element={<RouteContent />}>
          <Route index element={<DashboardPage />} />
          <Route path="weekly" element={<WeeklyPage />} />
          <Route path="materials" element={<MaterialsPage />} />
          <Route path="materials/:id" element={<MaterialDetailPage />} />
          <Route path="exams" element={<ExamsPage />} />
          <Route path="exams/new" element={<CreateExamPage />} />
          <Route path="exams/:id" element={<ExamOverviewPage />} />
          <Route path="attempts/:attemptId/play" element={<ExamPlayerPage />} />
          <Route path="attempts/:attemptId/report" element={<ExamResultPage />} />
          <Route path="weakness" element={<WeaknessPage />} />
          <Route path="reviews" element={<ReviewsPage />} />
          <Route path="reviews/:id" element={<ReviewSessionPage />} />
          <Route path="training" element={<TrainingPage />} />
          <Route path="training/:id" element={<TrainingSessionPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Route>
    </Routes>
  );
}
