import { Toaster as Sonner } from "sonner";

export const Toaster = () => (
  <Sonner
    theme="dark"
    position="bottom-right"
    toastOptions={{
      classNames: {
        toast: "!bg-popover !text-popover-foreground !border-border",
        description: "!text-muted-foreground",
      },
    }}
  />
);
