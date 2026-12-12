import { z } from 'zod'

export const loginSchema = z.object({
  email: z.string().trim().min(1, 'Email is required.').email('Enter a valid email address.').max(254, 'Email is too long.').transform((value) => value.toLowerCase()),
  password: z.string().min(1, 'Password is required.').max(128, 'Password must be 128 characters or fewer.'),
  store_code: z.string().trim().min(1, 'Store code is required.').max(64, 'Store code must be 64 characters or fewer.')
    .regex(/^[a-zA-Z0-9][a-zA-Z0-9_-]*$/, 'Use letters, numbers, hyphens, or underscores for the store code.').transform((value) => value.toUpperCase()),
})

export const cashierSchema = z.object({
  full_name: z.string().trim().min(1, 'Full name is required.').max(150, 'Name must be 150 characters or fewer.')
    .refine((value) => !/[\x00-\x1f]/.test(value), 'Name cannot contain control characters.'),
  email: loginSchema.shape.email,
  password: z.string().min(12, 'Use at least 12 characters.').max(128, 'Use 128 characters or fewer.')
    .regex(/[a-z]/, 'Include a lowercase letter.').regex(/[A-Z]/, 'Include an uppercase letter.')
    .regex(/[0-9]/, 'Include a number.').regex(/[^a-zA-Z0-9\s]/, 'Include a special character.')
    .refine((value) => !/[\x00-\x1f]/.test(value), 'Password cannot contain control characters.'),
})
