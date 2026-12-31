type LoginPageModule = typeof import("./LoginPage");

let loginPagePromise: Promise<LoginPageModule> | null = null;

export function preloadLoginPage(): Promise<LoginPageModule> {
  if (!loginPagePromise) {
    loginPagePromise = import("./LoginPage").catch((error) => {
      loginPagePromise = null;
      throw error;
    });
  }
  return loginPagePromise;
}
